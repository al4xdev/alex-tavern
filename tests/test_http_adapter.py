"""HTTP adapter integration tests over FastAPI + real RuntimeState + FileStore."""

import json
from _thread import RLock
from collections.abc import Callable
from pathlib import Path
from typing import cast

import httpx
from test_llm_exchange_connections import Bytes

from backend_frontend.http.app import create_app
from backend_frontend.http.contracts import AppDependencies
from backend_logic.llm.evidence.contracts import SanitizedRecord
from backend_logic.llm.evidence.journal.event.observer import JournalEvents
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.runtime.application.contracts import ConfigurationBinding, RuntimeState
from backend_logic.runtime.config.active.run import run as select_active
from backend_logic.runtime.config.decode.run import run as decode_config
from backend_logic.runtime.config.defaults.run import run as defaults
from backend_logic.runtime.paths import RuntimePaths
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry


class _NoopPlugins:
    def boot(self, initial: Registry) -> None:
        return None

    async def cleanup_failed_setups(self) -> Registry:
        raise AssertionError("HTTP adapter tests do not run plugin setup cleanup")

    def bind_host(self, runtime: RuntimeState) -> None:
        return None

    async def shutdown(self) -> None:
        return None


class _NoopDebugLog:
    async def append(self, session_id: SessionId, record: SanitizedRecord) -> None:
        return None


def _deps(
    runtime: RuntimeState,
    *,
    clock: Callable[[], str],
    new_operation_id: Callable[[], str],
    new_session_id: Callable[[], str],
    version: str = "2.0.0-test",
) -> AppDependencies:
    """Bind the real journal event ports, exactly like server.open_app."""
    events = JournalEvents(store=runtime.store, locks=runtime.locks, recorded_at=clock)
    return AppDependencies(
        runtime=runtime,
        events=events,
        turn_sinks=events.as_turn_sinks(),
        clock=clock,
        new_operation_id=new_operation_id,
        new_session_id=new_session_id,
        version=version,
    )


def _json_reply(payload: JsonValue) -> httpx.Response:
    body: JsonValue = {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
    }
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


def _schema_name(req: httpx.Request) -> str:
    body = cast(dict[str, object], json.loads(req.content.decode()))
    fmt = cast(dict[str, object], body.get("response_format", {}))
    js = cast(dict[str, object], fmt.get("json_schema", {}))
    return str(js.get("name", ""))


def _perspective_reply(req: httpx.Request) -> httpx.Response:
    body = cast(dict[str, object], json.loads(req.content.decode()))
    fmt = cast(dict[str, object], body.get("response_format", {}))
    js = cast(dict[str, object], fmt.get("json_schema", {}))
    schema = cast(dict[str, object], js.get("schema", {}))
    props = cast(dict[str, object], schema.get("properties", {}))
    people = cast(dict[str, object], props.get("people", {}))
    items = cast(dict[str, object], people.get("items", {}))
    item_props = cast(dict[str, object], items.get("properties", {}))
    actor_ref = cast(dict[str, object], item_props.get("actor_ref", {}))
    refs = cast(list[str], actor_ref.get("enum", []))
    return _json_reply(
        {"people": [{"actor_ref": ref, "known_name": ref, "reference": ref} for ref in refs]}
    )


def _runtime_for(tmp_path: Path, client: httpx.AsyncClient) -> RuntimeState:
    data_root = tmp_path / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    store = FileStore(data_root)
    registry = Registry((Llama(), DeepSeek()))
    specifications = registry.specifications()
    stored = decode_config(defaults(specifications), registry=specifications)
    return RuntimeState(
        RuntimePaths(data_root, data_root),
        store,
        LockRegistry(),
        RLock(),
        ConfigurationBinding(stored, select_active(stored), registry),
        client,
        _NoopPlugins(),
        _NoopDebugLog(),
    )


def _start_payload() -> dict[str, JsonValue]:
    return {
        # Source StartSessionRequest / setup.js characterFromCard: nested {mind, body}.
        "characters": {
            "C1": {
                "mind": {
                    "name": "Ana",
                    "personality": "observant",
                    "knowledge": ["tavern"],
                    "current_mood": "calm",
                },
                "body": {"name": "Ana"},
            },
            "C2": {
                "mind": {
                    "name": "Bruno",
                    "personality": "guarded",
                    "knowledge": ["secret"],
                    "current_mood": "alert",
                },
                "body": {"name": "Bruno"},
            },
        },
        "scene": {
            "location": "Taverna do Porto",
            "time_of_day": "evening",
            "present_characters": ["C1", "C2", "Player"],
            "physical_facts": {"lighting": "candlelight"},
        },
        "controlled_character_id": "C1",
        "narrator_directives": "Keep scenes grounded.",
    }


def _narrator_payload() -> JsonValue:
    return {
        "scene_blocking": {
            "character_zones": {"Ana": "hearth", "Bruno": "doorway"},
            "action_location": "tavern main hall",
            "spatial_constraints": ["wooden counter"],
            "destination_reachable_this_beat": True,
        },
        "next_speakers": ["Bruno"],
        "perception_events": [
            {
                "event_kind": "observation",
                "subject_id": "Ana",
                "content": "Ana cumprimenta Bruno junto ao balcao.",
                "witness_ids": ["Ana", "Bruno"],
            }
        ],
        "scene_update": None,
        "mood_updates": {"Bruno": "suspicious"},
        "physical_proposal": {
            "base_revision": 0,
            "base_front_revision": 0,
            "owner_front": None,
            "consulted_refs": [],
            "reads": [],
            "registrations": [],
            "transitions": [],
            "body_updates": [],
        },
        "zone_moves": None,
        "zone_link_updates": None,
        "decision_requests": [],
        "decision_responses": [],
        "time_skip_ticks": 0,
        "time_skip_summary": "",
        "manifested_event_index": None,
    }


def _id_counters() -> tuple[Callable[[], str], Callable[[], str], list[str]]:
    op_counter = 0
    sess_counter = 0
    generated_ops: list[str] = []

    def new_op() -> str:
        nonlocal op_counter
        op_counter += 1
        op_id = f"op-{op_counter}"
        generated_ops.append(op_id)
        return op_id

    def new_sess() -> str:
        nonlocal sess_counter
        sess_counter += 1
        return f"sess-{sess_counter}"

    return new_op, new_sess, generated_ops


async def test_http_health_version_and_session_lifecycle(tmp_path: Path) -> None:
    def handle_model(req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        if schema == "scenario_opening_suggestions":
            return _json_reply(
                {
                    "suggestions": [
                        {
                            "event": "Uma rajada de vento abre a porta da taverna.",
                            "conversation_hook": (
                                "Quem estiver perto da entrada tera motivo para comentar."
                            ),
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
            )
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
        if schema == "character_move_suggestions":
            return _json_reply(
                {
                    "suggestions": [
                        {
                            "speech": "Podemos conversar perto da lareira.",
                            "thought": "Aqui ha ouvidos demais junto a porta.",
                            "action_intent": None,
                        },
                        {
                            "speech": "",
                            "thought": "Vou verificar se a janela esta bem fechada.",
                            "action_intent": "Caminha ate a janela",
                        },
                        {
                            "speech": "O tempo piorou muito desde o entardecer.",
                            "thought": "Quero testar se ele esta disposto a falar.",
                            "action_intent": None,
                        },
                    ]
                }
            )
        return httpx.Response(400, json={"error": f"unexpected schema: {schema}"})

    new_op, new_sess, generated_ops = _id_counters()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_model)) as model_client:
        app = create_app(
            _deps(
                _runtime_for(tmp_path, model_client),
                clock=lambda: "2026-01-01T00:00:00+00:00",
                new_operation_id=new_op,
                new_session_id=new_sess,
                version="2.0.0-test",
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as api:
            health = await api.get("/health")
            assert health.status_code == 200
            assert health.json() == {"status": "ok"}

            version = await api.get("/version")
            assert version.status_code == 200
            assert version.json() == {"version": "2.0.0-test"}

            sessions_empty = await api.get("/sessions")
            assert sessions_empty.status_code == 200
            assert sessions_empty.json() == []  # source bare array

            started = await api.post("/session/start", json=_start_payload())
            assert started.status_code == 200
            start_data = started.json()
            sid = start_data["session_id"]
            # Source StartSessionResponse: exactly session_id + presented state.
            assert set(start_data) == {"session_id", "state"}
            assert start_data["state"]["revision"] == 0

            sessions_listed = await api.get("/sessions")
            assert sessions_listed.status_code == 200
            listed = sessions_listed.json()
            assert len(listed) == 1
            assert listed[0]["session_id"] == sid

            openings = await api.post(f"/session/{sid}/opening-suggestions")
            assert openings.status_code == 200
            openings_data = openings.json()
            assert len(openings_data["suggestions"]) == 3
            openings_op_id = generated_ops[-1]

            retried_openings = await api.get(
                f"/session/{sid}/presentation/opening-suggestions",
                params={"operation_id": openings_op_id},
            )
            assert retried_openings.status_code == 200
            assert retried_openings.json() == openings_data

            turn = await api.post(
                f"/session/{sid}/turn",
                json={"speech": "Boa noite, Bruno.", "thought": "Preciso observar."},
            )
            assert turn.status_code == 200
            turn_data = turn.json()
            assert turn_data["turn_number"] == 1
            assert len(turn_data["character_responses"]) == 1
            assert turn_data["character_responses"][0]["thought"] is None
            assert "SECRET-THOUGHT-BRUNO-PRIVATE" not in turn.text

            openings_after_turn = await api.post(f"/session/{sid}/opening-suggestions")
            assert openings_after_turn.status_code == 409

            suggested = await api.post(f"/session/{sid}/suggest")
            assert suggested.status_code == 200
            suggested_data = suggested.json()
            assert len(suggested_data["suggestions"]) == 3
            suggest_op_id = generated_ops[-1]

            retried_suggest = await api.get(
                f"/session/{sid}/presentation/suggestions",
                params={"operation_id": suggest_op_id},
            )
            assert retried_suggest.status_code == 200
            # Source: only the /suggest route's response model adds `error: null`.
            assert suggested_data.pop("error") is None
            assert retried_suggest.json() == suggested_data

            state_resp = await api.get(f"/session/{sid}/state")
            assert state_resp.status_code == 200
            state_data = state_resp.json()
            assert state_data["revision"] == 1
            assert state_data["canUndo"] is True

            history_resp = await api.get(f"/session/{sid}/history")
            assert history_resp.status_code == 200
            history_items = history_resp.json()  # source bare array
            assert len(history_items) >= 2
            assert "SECRET-THOUGHT-BRUNO-PRIVATE" not in history_resp.text

            presence_ok = await api.post(
                f"/session/{sid}/presence",
                json={"present_characters": ["C1", "Player"], "expected_revision": 1},
            )
            assert presence_ok.status_code == 200
            assert presence_ok.json()["revision"] == 2

            presence_conflict = await api.post(
                f"/session/{sid}/presence",
                json={"present_characters": ["C1", "C2", "Player"], "expected_revision": 1},
            )
            assert presence_conflict.status_code == 409

            # Source StrictModel / Field(ge=0) request validation.
            for path, bad in (
                ("presence", {"present_characters": ["C1"], "expected_revision": -1}),
                ("presence", {"present_characters": ["C1"], "expected_revision": 1, "x": 1}),
                ("turn", {"speech": "oi", "speach": "typo"}),
                (
                    "setup",
                    {
                        "controlled_character_id": "C1",
                        "characters": {},
                        "scene": {},
                        "expected_revision": -1,
                    },
                ),
            ):
                method = api.put if path == "setup" else api.post
                rejected = await method(f"/session/{sid}/{path}", json=bad)
                assert rejected.status_code == 422, (path, rejected.text)

            presence_undo = await api.post(f"/session/{sid}/presence/undo")
            assert presence_undo.status_code == 200
            presence_undo_data = presence_undo.json()
            assert presence_undo_data["restored"] is True
            assert presence_undo_data["revision"] == 3

            snapshot = (await api.get(f"/session/{sid}/setup")).json()
            # Source SessionSetupUpdateRequest: the full editable snapshot + loaded revision.
            setup_body = {
                "controlled_character_id": snapshot["player"]["controlled_character_id"],
                "characters": snapshot["characters"],
                "scene": snapshot["scene"] | {"location": "Cais do Porto", "time_of_day": "night"},
                "narrator_directives": snapshot["narrator_directives"],
                "character_preset_ids": snapshot["character_preset_ids"],
                "expected_revision": snapshot["revision"],
            }
            setup_resp = await api.put(f"/session/{sid}/setup", json=setup_body)
            assert setup_resp.status_code == 200, setup_resp.text
            setup_data = setup_resp.json()
            assert set(setup_data) == {"changed", "state"} and setup_data["changed"] is True
            assert setup_data["state"]["scene"]["location"] == "Cais do Porto"
            stale = await api.put(f"/session/{sid}/setup", json=setup_body)
            assert stale.status_code == 409
            assert set(stale.json()) == {"detail"}

            undo_resp = await api.post(f"/session/{sid}/undo")
            assert undo_resp.status_code == 200
            undo_data = undo_resp.json()
            # Source undo: {undone, state} with the presented reader state.
            assert set(undo_data) == {"undone", "state"} and undo_data["undone"] is True
            assert undo_data["state"]["session_id"] == sid

            fork_resp = await api.post(f"/session/{sid}/fork")
            assert fork_resp.status_code == 200
            fork_data = fork_resp.json()
            assert set(fork_data) == {"session_id"} and fork_data["session_id"] != sid

            delete_resp = await api.delete(f"/session/{sid}")
            assert delete_resp.status_code == 200
            assert delete_resp.json() == {"deleted": True}

            missing_after_delete = await api.get(f"/session/{sid}/state")
            assert missing_after_delete.status_code == 404
            gone = missing_after_delete.json()
            assert gone["error"] == "session_not_found" and gone["session_id"] == sid


async def test_http_error_mapping_and_compaction_routes(tmp_path: Path) -> None:
    def handle_model(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "no model calls expected"})

    new_op, new_sess, _ = _id_counters()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_model)) as model_client:
        app = create_app(
            _deps(
                _runtime_for(tmp_path, model_client),
                clock=lambda: "2026-01-01T00:00:00+00:00",
                new_operation_id=new_op,
                new_session_id=new_sess,
                version="2.0.0-test",
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as api:
            missing_turn = await api.post("/session/missing/turn", json={"speech": "Oi"})
            assert missing_turn.status_code == 404

            started = await api.post("/session/start", json=_start_payload())
            assert started.status_code == 200
            sid = started.json()["session_id"]

            empty_turn = await api.post(f"/session/{sid}/turn", json={})
            # Source global ValueError handler: 422 {error: invalid_request, detail}.
            assert empty_turn.status_code == 422
            assert empty_turn.json()["error"] == "invalid_request"

            missing_presentation = await api.get(
                f"/session/{sid}/presentation/suggestions",
                params={"operation_id": "op-missing"},
            )
            assert missing_presentation.status_code == 409
            assert missing_presentation.json()["error"] == "presentation_unavailable"

            compacted = await api.post(f"/session/{sid}/compact")
            assert compacted.status_code == 200
            compact_data = compacted.json()
            # Source CompactResponse: every key present.
            assert set(compact_data) == {
                "compacted",
                "status",
                "trigger",
                "compaction_id",
                "reason",
                "evicted_records",
                "kept_records",
                "cutoff_turn_number",
                "estimated_context_tokens",
                "threshold_tokens",
                "context_max",
                "undo_depth",
                "error",
            }
            assert compact_data["compacted"] is False and compact_data["trigger"] == "manual"

            restored = await api.post(f"/session/{sid}/restore_compaction")
            assert restored.status_code == 200
            restored_data = restored.json()
            assert set(restored_data) == {
                "restored",
                "undone",
                "compaction_id",
                "reason",
                "history_length",
                "restored_records",
                "preserved_through_turn",
                "remaining_undo_depth",
                "plugin_conflicts",
                "error",
            }
            assert restored_data["restored"] is False and restored_data["plugin_conflicts"] == []
