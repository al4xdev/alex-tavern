"""/turn viewer projection (source Runner._reader_turn) over the real logical turn.

The model is an httpx.MockTransport. The HTTP response must agree with the reader's own
GET /state projection of the same turn. The fail-closed projection itself is tested
with turn.execute (its owner); this file checks the wire and the journal binding.
"""

import json
from pathlib import Path

import httpx
from test_diagnostics_http import _handler
from test_http_adapter import _deps, _id_counters, _runtime_for, _start_payload

from backend_frontend.http.app import create_app


async def test_turn_response_is_the_readers_projection_and_fails_closed(tmp_path: Path) -> None:
    seen: list[bytes] = []
    new_op, new_sess, _ = _id_counters()
    async with httpx.AsyncClient(transport=_handler(seen)) as model_client:
        runtime = _runtime_for(tmp_path, model_client)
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
            turn = await api.post(f"/session/{sid}/turn", json={"speech": "Boa noite, Bruno."})
            assert turn.status_code == 200, turn.text
            data = turn.json()
            # Source PlayerTurnResponse key set.
            assert set(data) == {
                "narration",
                "character_responses",
                "next_speakers",
                "beats",
                "burst_stop_reason",
                "turn_number",
                "effective_input",
                "transformed_fields",
                "automatic_compaction",
                "error",
            }
            assert "SECRET-THOUGHT-BRUNO-PRIVATE" not in turn.text
            state = (await api.get(f"/session/{sid}/state")).json()
            rows = [row for row in state["history"] if row["turn_number"] == data["turn_number"]]
            [reply] = data["character_responses"]
            spoken = [
                row
                for row in rows
                if row["speakerRoutingId"] == "C2" and row["content_type"] == "speech"
            ]
            # Label and text are exactly the reader's own history row, never canonical.
            assert reply["speaker"] == spoken[0]["speaker"]
            assert reply["speech"] == spoken[0]["content"]
            assert reply["thought"] is None
            narrations = [row["content"] for row in rows if row["content_type"] == "narration"]
            assert data["narration"] in narrations
            # Source BeatResult list and stop reason string, projected like the top level.
            assert isinstance(data["beats"], list) and data["beats"]
            assert data["beats"][0]["character_responses"] == data["character_responses"]
            assert isinstance(data["burst_stop_reason"], str)
            assert "SECRET-THOUGHT-BRUNO-PRIVATE" not in json.dumps(data["beats"])

            # The turn's evidence ports are bound to the journal (owner-only lines).
            journal = runtime.store.root / "sessions" / sid / "debug.jsonl"
            agents = [
                line["agent"]
                for line in map(json.loads, journal.read_text().splitlines())
                if line["kind"] == "event"
            ]
            assert agents[:2] == ["turn_input", "turn_input_effective"]
