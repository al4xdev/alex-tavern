"""Diagnostics routes over create_app + real RuntimeState/FileStore + persisted journal.

The model is an httpx.MockTransport: no network, no real provider. Evidence flows from
the real logical calls into JournalSink and back out through debug_log/analysis_debug,
and replay re-dispatches a recorded body through the same logical call owner.
"""

import json
from pathlib import Path

import httpx
from test_http_adapter import (
    _deps,
    _id_counters,
    _json_reply,
    _narrator_payload,
    _perspective_reply,
    _runtime_for,
    _schema_name,
    _start_payload,
)

from backend_frontend.http.app import create_app
from backend_logic.llm.evidence.journal.sink import JournalSink
from backend_logic.storage.files import JsonValue

_OPENINGS: JsonValue = {
    "suggestions": [
        {
            "event": "Uma rajada de vento abre a porta da taverna.",
            "conversation_hook": "Quem estiver perto da entrada tera motivo para comentar.",
        },
        {
            "event": "Um copo cai e se parte perto do balcao.",
            "conversation_hook": "Quem notar o barulho tera motivo para comentar.",
        },
        {
            "event": "Passos apressados descem a escada de madeira.",
            "conversation_hook": "Quem ouvir os passos tera motivo para comentar.",
        },
    ]
}


def _handler(seen: list[bytes]) -> httpx.MockTransport:
    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(req.content)
        schema = _schema_name(req)
        if schema == "scenario_opening_suggestions":
            return _json_reply(_OPENINGS)
        if schema == "perspective_identity":
            return _perspective_reply(req)
        if schema == "narrator_turn":
            return _json_reply(_narrator_payload())
        if schema == "prose_narration":
            return _json_reply({"narration": "Ana acena discretamente para Bruno na taverna."})
        if schema == "character_response":
            return _json_reply(
                {
                    "speech": "Boa noite, Ana. O que a traz aqui?",
                    "thought": "SECRET-THOUGHT-BRUNO-PRIVATE",
                    "action_intent": None,
                }
            )
        return httpx.Response(400, json={"error": f"unexpected schema: {schema}"})

    return httpx.MockTransport(handle)


async def test_debug_evidence_replay_undo_and_delete_over_http(tmp_path: Path) -> None:
    seen: list[bytes] = []
    new_op, new_sess, _ops = _id_counters()
    async with httpx.AsyncClient(transport=_handler(seen)) as model_client:
        runtime = _runtime_for(tmp_path, model_client)
        runtime.sink = JournalSink(
            store=runtime.store, locks=runtime.locks, recorded_at=lambda: "2026-12-01T00:00Z"
        )
        app = create_app(
            _deps(
                runtime,
                clock=lambda: "2026-12-01T00:00:00+00:00",
                new_operation_id=new_op,
                new_session_id=new_sess,
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as api:
            sid = (await api.post("/session/start", json=_start_payload())).json()["session_id"]
            empty = await api.get(f"/session/{sid}/debug_log")
            assert empty.status_code == 200 and empty.json() == []
            assert (await api.post(f"/session/{sid}/opening-suggestions")).status_code == 200
            turn = await api.post(f"/session/{sid}/turn", json={"speech": "Boa noite, Bruno."})
            assert turn.status_code == 200

            # --- debug_log: every record carries the routing envelope, newest last.
            log = await api.get(f"/session/{sid}/debug_log", params={"limit": 1000})
            assert log.status_code == 200
            assert log.headers["cache-control"] == "no-store"
            entries = log.json()
            assert entries, "real logical calls must persist evidence"
            for entry in entries:
                assert entry["session_id"] == sid
                assert isinstance(entry["turn_number"], int)
                assert isinstance(entry["agent"], str) and entry["agent"]
                assert entry["classification"] == "owner_private"
            dispatched = [
                entry
                for entry in entries
                if entry["kind"] == "llm_attempt" and entry["phase"] == "post_dispatch"
            ]
            assert len(dispatched) == len(seen)
            tail = await api.get(f"/session/{sid}/debug_log", params={"limit": 2})
            assert tail.json() == entries[-2:]
            for bad in ("0", "1001", "x"):
                invalid = await api.get(f"/session/{sid}/debug_log", params={"limit": bad})
                assert invalid.status_code == 422

            # --- analysis_debug: exhaustive prefix pages.
            page = await api.post(f"/session/{sid}/analysis_debug", json={"offset": 0, "limit": 2})
            assert page.status_code == 200, page.text
            assert page.json() == {"entries": entries[:2], "next_offset": 2}
            whole = await api.post(f"/session/{sid}/analysis_debug", json={"limit": 1000})
            assert whole.json() == {"entries": entries, "next_offset": None}
            for body in ({"offset": -1}, {"limit": 0}, {"limit": 1001}, {"unknown": 1}):
                rejected = await api.post(f"/session/{sid}/analysis_debug", json=body)
                assert rejected.status_code == 422

            # --- analysis_state: protected canonical state, not the reader projection.
            state = await api.post(f"/session/{sid}/analysis_state")
            assert state.status_code == 200 and state.headers["cache-control"] == "no-store"
            canonical = state.json()
            assert canonical["session_id"] == sid and "history" in canonical

            # --- replay: re-dispatch the latest recorded character call with an edit.
            character = [e for e in dispatched if e["agent"] == "character"] or dispatched
            source = character[-1]
            before = len(seen)
            replay = await api.post(
                f"/session/{sid}/replay",
                json={"agent": source["agent"], "runs": 2, "append_to_system": "REPLAY-PROBE"},
            )
            assert replay.status_code == 200, replay.text
            result = replay.json()
            assert result["source_kind"] == "log" and result["transport"] == "http"
            assert result["turn_number"] == source["turn_number"]
            assert result["source_payload_sha256"] != result["payload_sha256"]
            assert [run["chars"] for run in result["runs"]] == [
                len(run["content"]) for run in result["runs"]
            ]
            assert len(result["runs"]) == 2 and len(seen) == before + 2
            sent = json.loads(seen[-1])
            assert any("REPLAY-PROBE" in str(m.get("content")) for m in sent["messages"])
            after_replay = (
                await api.get(f"/session/{sid}/debug_log", params={"limit": 1000})
            ).json()
            replay_agents = {e["agent"] for e in after_replay[len(entries) :]}
            assert replay_agents == {f"http-replay:{source['agent']}"}

            refusals = [
                {"agent": "nobody"},
                {"agent": source["agent"], "occurrence": 999},
                {"agent": source["agent"], "replace_new": "x"},
                {"agent": source["agent"], "runs": 6},
                {"agent": source["agent"], "typo_append_to_system": "x"},
            ]
            for body in refusals:
                refused = await api.post(f"/session/{sid}/replay", json=body)
                assert refused.status_code == 422, body
            missing_replay = await api.post("/session/missing/replay", json={"agent": "x"})
            assert missing_replay.status_code == 404

            # --- undo keeps append-only evidence; delete removes it with the session.
            count = len(after_replay)
            assert (await api.post(f"/session/{sid}/undo")).status_code == 200
            kept = (await api.get(f"/session/{sid}/debug_log", params={"limit": 1000})).json()
            # Undo never rewrites earlier lines; it appends the source `undo` event.
            assert kept[:count] == after_replay and len(kept) == count + 1
            undo_line = kept[-1]
            assert undo_line["kind"] == "event" and undo_line["agent"] == "undo"
            assert undo_line["evidence_version"] == 2
            assert undo_line["turn_number"] == source["turn_number"]
            assert undo_line["removed_records"] >= 1
            journal = runtime.store.path(f"sessions/{sid}/debug.jsonl")
            assert journal.exists()
            assert (await api.delete(f"/session/{sid}")).status_code == 200
            assert not journal.exists()
            for path in ("debug_log",):
                assert (await api.get(f"/session/{sid}/{path}")).status_code == 404
            for path in ("analysis_state", "analysis_debug"):
                gone = await api.post(f"/session/{sid}/{path}", json={})
                assert gone.status_code == 404
