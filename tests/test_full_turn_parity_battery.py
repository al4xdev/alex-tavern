"""Full turn HTTP parity battery and domain invariants over FastAPI + RuntimeState."""

import json
import re
from _thread import RLock
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from test_http_adapter import _NoopDebugLog
from test_llm_exchange_connections import Bytes

from backend_frontend.http.app import create_app
from backend_frontend.http.contracts import AppDependencies
from backend_logic.llm.evidence.journal.event.observer import JournalEvents
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.runtime.application.contracts import ConfigurationBinding, RuntimeState
from backend_logic.runtime.build.contracts import BuildInfo
from backend_logic.runtime.config.active.run import run as select_active
from backend_logic.runtime.config.decode.run import run as decode_config
from backend_logic.runtime.config.defaults.run import run as defaults
from backend_logic.runtime.paths import RuntimePaths
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.load.run import run as run_load_state
from backend_logic.sessions.turn.execute.contracts import TurnSinks
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


@dataclass
class _CapturedCall:
    url: str
    headers: dict[str, str]
    schema_name: str
    body: dict[str, JsonValue]
    messages_text: str
    max_tokens: int


TEST_BUILD = BuildInfo(commit="test-commit", debug=False)


def _as_dict(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value


def _as_list(value: JsonValue) -> list[JsonValue]:
    assert isinstance(value, list)
    return value


def _as_str(value: JsonValue) -> str:
    assert isinstance(value, str)
    return value


def _as_int(value: JsonValue) -> int:
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _json_reply(payload: JsonValue) -> httpx.Response:
    body: JsonValue = {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
    }
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


def _decode_request(req: httpx.Request) -> _CapturedCall:
    raw_obj: JsonValue = json.loads(req.content.decode())
    body = _as_dict(raw_obj)
    schema_name = ""
    raw_fmt = body.get("response_format")
    if isinstance(raw_fmt, dict):
        raw_js = raw_fmt.get("json_schema")
        if isinstance(raw_js, dict):
            raw_name = raw_js.get("name")
            if isinstance(raw_name, str):
                schema_name = raw_name
    raw_messages = _as_list(body.get("messages", []))
    parts: list[str] = []
    for item in raw_messages:
        msg = _as_dict(item)
        parts.append(_as_str(msg.get("content", "")))
    max_tokens = _as_int(body.get("max_tokens", 0))
    return _CapturedCall(
        url=str(req.url),
        headers={k.lower(): v for k, v in req.headers.items()},
        schema_name=schema_name,
        body=body,
        messages_text="\n".join(parts),
        max_tokens=max_tokens,
    )


def _extract_base_revision(schema: dict[str, JsonValue], token: str = "base_revision") -> int:
    # Both tokens are single-value enums pinned to the canonical revisions
    # (ref director_physical.py:196-197); the front token advances once per input.
    props = _as_dict(schema["properties"])
    phys = _as_dict(props["physical_proposal"])
    phys_props = _as_dict(phys["properties"])
    base_rev = _as_dict(phys_props[token])
    enum_vals = base_rev.get("enum")
    if isinstance(enum_vals, list) and enum_vals:
        return _as_int(enum_vals[0])
    return 0


def _schema_from_call(call: _CapturedCall) -> dict[str, JsonValue]:
    raw_fmt = call.body.get("response_format")
    if isinstance(raw_fmt, dict):
        raw_js = raw_fmt.get("json_schema")
        if isinstance(raw_js, dict):
            raw_schema = raw_js.get("schema")
            if isinstance(raw_schema, dict):
                return raw_schema
    marker = "Do not add markdown or keys outside the schema:\n"
    idx = call.messages_text.rfind(marker)
    assert idx != -1, "Could not locate JSON schema in request"
    tail = call.messages_text[idx + len(marker) :]
    line = tail.splitlines()[0]
    return _as_dict(json.loads(line))


def _perspective_reply(call: _CapturedCall) -> httpx.Response:
    schema = _schema_from_call(call)
    props = _as_dict(schema["properties"])
    people = _as_dict(props["people"])
    items = _as_dict(people["items"])
    item_props = _as_dict(items["properties"])
    actor_ref = _as_dict(item_props["actor_ref"])
    refs = _as_list(actor_ref["enum"])
    return _json_reply(
        {
            "people": [
                {"actor_ref": _as_str(ref), "known_name": _as_str(ref), "reference": _as_str(ref)}
                for ref in refs
            ]
        }
    )


def _runtime_for(
    tmp_path: Path,
    client: httpx.AsyncClient,
    *,
    active_provider: str = "llama_cpp",
    deepseek_api_key: str = "",
    deepseek_model: str = "deepseek-v4-flash",
    compaction_probe: bool = False,
) -> RuntimeState:
    data_root = tmp_path / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    store = FileStore(data_root)
    registry = Registry((Llama(), DeepSeek()))
    specifications = registry.specifications()
    raw_defaults = defaults(specifications)
    assert isinstance(raw_defaults, dict)
    raw_defaults["active_provider"] = active_provider
    providers = _as_dict(raw_defaults["providers"])
    ds_cfg = _as_dict(providers["deepseek"])
    if deepseek_api_key:
        ds_cfg["api_key"] = deepseek_api_key
    ds_cfg["model"] = deepseek_model
    if compaction_probe:
        # Turn settings come from the active configuration per request, so the
        # automatic-compaction probe is configured here, not injected separately.
        raw_defaults["automatic_compaction_enabled"] = True
        raw_defaults["automatic_compaction_threshold_percent"] = 1
        raw_defaults["compaction_keep_recent_turns"] = 2
        local = _as_dict(providers["llama_cpp"])
        local["context_max"] = 2048
        local["max_tokens_narrator"] = 2048
        local["max_tokens_character"] = 1024
        local["summarizer_max_tokens"] = 1024
    stored = decode_config(raw_defaults, registry=specifications)
    return RuntimeState(
        RuntimePaths(data_root, data_root),
        store,
        LockRegistry(),
        RLock(),
        ConfigurationBinding(stored, select_active(stored), registry),
        client,
        _NoopDebugLog(),
    )


def _events(runtime: RuntimeState) -> JournalEvents:
    return JournalEvents(
        store=runtime.store, locks=runtime.locks, recorded_at=lambda: "2026-01-01T00:00:00+00:00"
    )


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


def _start_payload_three() -> dict[str, JsonValue]:
    return {
        "characters": {
            "C1": {
                # Source main.CharacterInput: nested {mind, body} as setup.js sends it.
                "mind": {
                    "name": "Ana",
                    "personality": "SECRET-PERS-ANA",
                    "knowledge": ["SECRET-KNOW-ANA"],
                    "current_mood": "calm",
                },
                "body": {"name": "Ana"},
            },
            "C2": {
                # Source main.CharacterInput: nested {mind, body} as setup.js sends it.
                "mind": {
                    "name": "Bruno",
                    "personality": "SECRET-PERS-BRUNO",
                    "knowledge": ["SECRET-KNOW-BRUNO"],
                    "current_mood": "alert",
                },
                "body": {"name": "Bruno"},
            },
            "C3": {
                # Source main.CharacterInput: nested {mind, body} as setup.js sends it.
                "mind": {
                    "name": "Caio",
                    "personality": "SECRET-PERS-CAIO",
                    "knowledge": ["SECRET-KNOW-CAIO"],
                    "current_mood": "relaxed",
                },
                "body": {"name": "Caio"},
            },
        },
        "scene": {
            "location": "Taverna do Porto",
            "time_of_day": "evening",
            "present_characters": ["C1", "C2", "C3", "Player"],
            "physical_facts": {"lighting": "candlelight"},
        },
        "controlled_character_id": "C1",
        "narrator_directives": "Keep scenes grounded.",
    }


def _narrator_payload(
    *,
    next_speakers: list[JsonValue],
    mood_updates: dict[str, JsonValue] | None = None,
    perception_events: list[JsonValue] | None = None,
    base_revision: int = 0,
    base_front_revision: int = 0,
) -> JsonValue:
    return {
        "scene_blocking": {
            "character_zones": {"Ana": "hearth", "Bruno": "doorway", "Caio": "bar"},
            "action_location": "tavern main hall",
            "spatial_constraints": ["wooden counter"],
            "destination_reachable_this_beat": True,
        },
        "next_speakers": next_speakers,
        "perception_events": (
            [
                {
                    "event_kind": "observation",
                    "subject_id": "Ana",
                    "content": "Ana observa o salao da taverna.",
                    "witness_ids": ["Ana", "Bruno", "Caio"],
                }
            ]
            if perception_events is None
            else perception_events
        ),
        "scene_update": None,
        "mood_updates": mood_updates,
        "physical_proposal": {
            "base_revision": base_revision,
            "base_front_revision": base_front_revision,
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


@dataclass
class _BatteryState:
    turn_phase: int = 0
    t1_char_calls: int = 0
    t3_char_calls: int = 0
    captured: list[_CapturedCall] = field(default_factory=list)


async def test_multi_turn_http_parity_and_domain_invariants(tmp_path: Path) -> None:
    state = _BatteryState()

    def handle_model(req: httpx.Request) -> httpx.Response:
        call = _decode_request(req)
        state.captured.append(call)
        schema = call.schema_name

        if schema == "scenario_opening_suggestions":
            return _json_reply(
                {
                    "suggestions": [
                        {
                            "event": "Uma rajada de vento abre a porta da taverna.",
                            "conversation_hook": "Quem estiver perto da entrada reage.",
                        },
                        {
                            "event": "Um copo cai perto do balcao.",
                            "conversation_hook": "Quem notar o barulho comenta.",
                        },
                        {
                            "event": "Passos apressados descem a escada.",
                            "conversation_hook": "Todos olham para a escada.",
                        },
                    ]
                }
            )
        if schema == "perspective_identity":
            return _perspective_reply(call)

        if schema == "narrator_turn":
            base_rev = _extract_base_revision(_schema_from_call(call))
            base_front_rev = _extract_base_revision(_schema_from_call(call), "base_front_revision")
            if state.turn_phase == 1:
                return _json_reply(
                    _narrator_payload(
                        next_speakers=["Bruno", "Caio"],
                        mood_updates={"Bruno": "suspicious"},
                        base_revision=base_rev,
                        base_front_revision=base_front_rev,
                    )
                )
            if state.turn_phase == 2:
                return _json_reply(
                    _narrator_payload(
                        next_speakers=["Bruno"],
                        perception_events=[
                            {
                                "event_kind": "observation",
                                "subject_id": "Ana",
                                "content": "Ana sussurra perto de Bruno.",
                                "witness_ids": ["Ana", "Bruno"],
                            }
                        ],
                        base_revision=base_rev,
                        base_front_revision=base_front_rev,
                    )
                )
            if state.turn_phase == 3:
                return _json_reply(
                    _narrator_payload(
                        next_speakers=["Bruno", "Caio"],
                        base_revision=base_rev,
                        base_front_revision=base_front_rev,
                    )
                )
            return _json_reply(
                _narrator_payload(
                    next_speakers=["Bruno"],
                    base_revision=base_rev,
                    base_front_revision=base_front_rev,
                )
            )

        if schema == "prose_narration":
            return _json_reply({"narration": "A conversa prossegue junto ao balcao da taverna."})

        if schema == "character_response":
            if state.turn_phase == 1:
                state.t1_char_calls += 1
                if state.t1_char_calls == 1:
                    return _json_reply(
                        {
                            "speech": "Boa noite, Ana. Tudo tranquilo por aqui.",
                            "thought": "SECRET-THOUGHT-BRUNO-1",
                            "action_intent": None,
                        }
                    )
                return _json_reply(
                    {
                        "speech": "Boa noite a voces dois.",
                        "thought": "SECRET-THOUGHT-CAIO-1",
                        "action_intent": None,
                    }
                )
            if state.turn_phase == 2:
                return _json_reply(
                    {
                        "speech": "Guardarei SIGILO88.",
                        "thought": "SECRET-THOUGHT-BRUNO-2",
                        "action_intent": None,
                    }
                )
            if state.turn_phase == 3:
                state.t3_char_calls += 1
                if "You are Bruno." in call.messages_text:
                    return _json_reply(
                        {
                            "speech": "Vou repetir SIGILO88 em voz alta.",
                            "thought": "SECRET-THOUGHT-BRUNO-3",
                            "action_intent": None,
                        }
                    )
                return _json_reply(
                    {
                        "speech": "Entendido, vamos manter a calma.",
                        "thought": "SECRET-THOUGHT-CAIO-3",
                        "action_intent": None,
                    }
                )
            return _json_reply(
                {
                    "speech": "Seguimos com o plano da viagem.",
                    "thought": "SECRET-THOUGHT-BRUNO-4",
                    "action_intent": None,
                }
            )

        if schema == "character_move_suggestions":
            return _json_reply(
                {
                    "suggestions": [
                        {
                            "speech": "Podemos conversar perto da lareira.",
                            "thought": "Aqui ha ouvidos demais.",
                            "action_intent": None,
                        },
                        {
                            "speech": "",
                            "thought": "Vou checar a porta.",
                            "action_intent": "Caminha ate a porta",
                        },
                        {
                            "speech": "A noite esta fria.",
                            "thought": "Testando o clima.",
                            "action_intent": None,
                        },
                    ]
                }
            )

        if schema == "summarizer_output":
            return _json_reply({"story_summary": "Resumo consolidado dos turnos anteriores."})

        return httpx.Response(400, json={"error": f"unexpected schema: {schema}"})

    new_op, new_sess, generated_ops = _id_counters()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_model)) as model_client:
        runtime_main = _runtime_for(tmp_path / "main", model_client)
        app_main = create_app(
            AppDependencies(
                runtime=runtime_main,
                events=_events(runtime_main),
                turn_sinks=TurnSinks(),
                clock=lambda: "2026-01-01T00:00:00+00:00",
                new_operation_id=new_op,
                new_session_id=new_sess,
                build=TEST_BUILD,
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_main),
            base_url="http://test",
        ) as api:
            started = await api.post("/session/start", json=_start_payload_three())
            assert started.status_code == 200
            sid = _as_str(_as_dict(started.json())["session_id"])

            openings = await api.post(f"/session/{sid}/opening-suggestions")
            assert openings.status_code == 200
            openings_data = _as_dict(openings.json())
            assert len(_as_list(openings_data["suggestions"])) == 3
            openings_op_id = generated_ops[-1]

            retried_openings = await api.get(
                f"/session/{sid}/presentation/opening-suggestions",
                params={"operation_id": openings_op_id},
            )
            assert retried_openings.status_code == 200
            assert retried_openings.json() == openings_data

            # Turno 1 (público): Bruno e Caio respondem; pensamento de Bruno não vaza.
            state.turn_phase = 1
            t1 = await api.post(
                f"/session/{sid}/turn",
                json={"speech": "Boa noite a todos.", "thought": "SECRET-THOUGHT-ANA-1"},
            )
            assert t1.status_code == 200
            t1_data = _as_dict(t1.json())
            assert t1_data["turn_number"] == 1
            t1_resps = _as_list(t1_data["character_responses"])
            assert len(t1_resps) == 2
            for resp_item in t1_resps:
                assert _as_dict(resp_item)["thought"] is None
            assert "SECRET-THOUGHT-BRUNO-1" not in t1.text

            t1_char_calls = [c for c in state.captured if c.schema_name == "character_response"]
            assert len(t1_char_calls) == 2
            caio_t1_prompt = t1_char_calls[1].messages_text
            assert "SECRET-THOUGHT-BRUNO-1" not in caio_t1_prompt
            assert "SECRET-PERS-BRUNO" not in caio_t1_prompt

            # Turno 2 (sussurrado): Ana sussurra para C2 (Bruno).
            state.turn_phase = 2
            before_t2 = len(state.captured)
            t2 = await api.post(
                f"/session/{sid}/turn",
                json={"speech": "Use SIGILO88.", "audience": ["C2"]},
            )
            assert t2.status_code == 200
            t2_data = _as_dict(t2.json())
            # Bruno's whispered reply is persisted with audience [C2] only, so the
            # controlled reader's projected wire omits it, exactly as the source does
            # (original quirk: the reply excludes the whisperer). Checked in state below.
            assert _as_list(t2_data["character_responses"]) == []

            t2_char_calls = [
                c for c in state.captured[before_t2:] if c.schema_name == "character_response"
            ]
            assert len(t2_char_calls) == 1
            assert "THIS TURN IS A WHISPER" in t2_char_calls[0].messages_text

            saved_t2 = run_load_state(SessionId(sid), store=runtime_main.store).state
            assert saved_t2 is not None
            c2_records = [
                r for r in saved_t2.history.inputs[-1].records if r.speaker == ActorId("C2")
            ]
            c2_speech = [r for r in c2_records if r.content_type == "speech"]
            c2_thought = [r for r in c2_records if r.content_type == "thought"]
            assert len(c2_speech) == 1
            assert "SIGILO88" in c2_speech[0].content
            assert c2_speech[0].audience == [ActorId("C2")]
            assert c2_speech[0].audience_origin == "whisper"
            assert len(c2_thought) == 1
            assert c2_thought[0].audience is None

            # Turno 3 (guarda de sussurro em público + suggest)
            state.turn_phase = 3
            before_t3 = len(state.captured)
            t3 = await api.post(
                f"/session/{sid}/turn",
                json={"speech": "Falemos abertamente agora."},
            )
            assert t3.status_code == 200
            # Bruno: inicial + 1 retry da guarda de sussurro (2); Caio: 1 chamada.
            assert state.t3_char_calls == 3
            t3_data = _as_dict(t3.json())
            t3_resps = _as_list(t3_data["character_responses"])
            assert len(t3_resps) == 2
            t3_bruno_speech = _as_str(_as_dict(t3_resps[0])["speech"])
            assert "SIGILO88" not in t3_bruno_speech
            assert "[indistinct]" in t3_bruno_speech

            caio_t3_calls = [
                c
                for c in state.captured[before_t3:]
                if c.schema_name == "character_response" and "You are Caio." in c.messages_text
            ]
            assert len(caio_t3_calls) == 1
            caio_t3_prompt = caio_t3_calls[0].messages_text
            assert "Tudo tranquilo por aqui." in caio_t3_prompt
            assert "SIGILO88" not in caio_t3_prompt
            assert "SECRET-THOUGHT-BRUNO-1" not in caio_t3_prompt
            assert "SECRET-PERS-BRUNO" not in caio_t3_prompt

            before_suggest = len(state.captured)
            suggested = await api.post(f"/session/{sid}/suggest")
            assert suggested.status_code == 200
            suggested_data = _as_dict(suggested.json())
            assert len(_as_list(suggested_data["suggestions"])) == 3
            suggest_calls = [
                c
                for c in state.captured[before_suggest:]
                if c.schema_name == "character_move_suggestions"
            ]
            assert len(suggest_calls) == 1
            assert suggest_calls[0].max_tokens == 3 * 12288

        # Turno 4 (sessão separada com compactação automática + restore + undo + fork)
        runtime_compact = _runtime_for(tmp_path / "compact", model_client, compaction_probe=True)
        app_compact = create_app(
            AppDependencies(
                runtime=runtime_compact,
                events=_events(runtime_compact),
                turn_sinks=TurnSinks(),
                clock=lambda: "2026-01-01T00:00:00+00:00",
                new_operation_id=new_op,
                new_session_id=new_sess,
                build=TEST_BUILD,
            )
        )
        state.turn_phase = 4
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_compact),
            base_url="http://test",
        ) as api_c:
            started_c = await api_c.post("/session/start", json=_start_payload_three())
            assert started_c.status_code == 200
            sid_c = _as_str(_as_dict(started_c.json())["session_id"])

            long_speech = (
                "Ana e Bruno discutem os detalhes da viagem e os suprimentos na taverna antiga. "
                * 4
            )
            # 3 pre-turns ensure > keep_recent_turns=2 when the 4th turn probes compaction.
            for _ in range(3):
                r_pre = await api_c.post(f"/session/{sid_c}/turn", json={"speech": long_speech})
                assert r_pre.status_code == 200

            r_compact = await api_c.post(f"/session/{sid_c}/turn", json={"speech": long_speech})
            assert r_compact.status_code == 200
            compact_data = _as_dict(r_compact.json())
            auto_compact = _as_dict(compact_data["automatic_compaction"])
            assert auto_compact["status"] == "compacted"

            restored = await api_c.post(f"/session/{sid_c}/restore_compaction")
            assert restored.status_code == 200
            assert _as_dict(restored.json())["restored"] is True

            undone = await api_c.post(f"/session/{sid_c}/undo")
            assert undone.status_code == 200
            assert _as_dict(undone.json())["undone"] is True

            forked = await api_c.post(f"/session/{sid_c}/fork")
            assert forked.status_code == 200
            forked_sid = _as_str(_as_dict(forked.json())["session_id"])
            assert forked_sid != sid_c

            state_c = await api_c.get(f"/session/{forked_sid}/state")
            assert state_c.status_code == 200
            history_c = await api_c.get(f"/session/{forked_sid}/history")
            assert history_c.status_code == 200

    # Auditoria sistemática de invariantes em todos os payloads wire capturados
    forbidden_char_re = re.compile(r"\b(?:C1|C2|C3|Player|player|human)\b")
    for call in state.captured:
        if call.schema_name in {"character_response", "character_move_suggestions"}:
            match = forbidden_char_re.search(call.messages_text)
            assert match is None, (
                f"Forbidden marker {match.group(0)!r} in {call.schema_name} prompt"
            )
            assert "Player" not in call.messages_text
            assert "player" not in call.messages_text
            assert "human" not in call.messages_text
        if call.schema_name == "prose_narration":
            assert "SECRET-THOUGHT-" not in call.messages_text
            assert "SECRET-PERS-" not in call.messages_text
            assert "SECRET-KNOW-" not in call.messages_text


async def test_deepseek_provider_full_turn_parity_over_http(tmp_path: Path) -> None:
    captured_requests: list[_CapturedCall] = []

    def handle_deepseek(req: httpx.Request) -> httpx.Response:
        call = _decode_request(req)
        captured_requests.append(call)
        schema = _schema_from_call(call)
        props = _as_dict(schema["properties"])
        if "people" in props:
            return _perspective_reply(call)
        if "next_speakers" in props:
            base_rev = _extract_base_revision(schema)
            base_front_rev = _extract_base_revision(schema, "base_front_revision")
            return _json_reply(
                _narrator_payload(
                    next_speakers=["Bruno"],
                    mood_updates={"Bruno": "alert"},
                    base_revision=base_rev,
                    base_front_revision=base_front_rev,
                )
            )
        if "narration" in props:
            return _json_reply({"narration": "Ana cumprimenta Bruno junto ao balcao."})
        if "action_intent" in props:
            return _json_reply(
                {
                    "speech": "Boa noite, Ana. Tudo sob controle.",
                    "thought": "SECRET-THOUGHT-BRUNO-DS",
                    "action_intent": None,
                }
            )
        return httpx.Response(400, json={"error": "unexpected deepseek call"})

    new_op, new_sess, _ = _id_counters()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_deepseek)) as model_client:
        runtime_ds = _runtime_for(
            tmp_path,
            model_client,
            active_provider="deepseek",
            deepseek_api_key="sk-test-secret",
            deepseek_model="deepseek-v4-flash",
        )
        app = create_app(
            AppDependencies(
                runtime=runtime_ds,
                events=_events(runtime_ds),
                turn_sinks=TurnSinks(),
                clock=lambda: "2026-01-01T00:00:00+00:00",
                new_operation_id=new_op,
                new_session_id=new_sess,
                build=TEST_BUILD,
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as api:
            started = await api.post("/session/start", json=_start_payload_three())
            assert started.status_code == 200
            sid = _as_str(_as_dict(started.json())["session_id"])

            turn = await api.post(
                f"/session/{sid}/turn",
                json={"speech": "Boa noite, Bruno."},
            )
            assert turn.status_code == 200
            assert "sk-test-secret" not in turn.text
            turn_data = _as_dict(turn.json())
            assert turn_data["turn_number"] == 1

            state_resp = await api.get(f"/session/{sid}/state")
            assert state_resp.status_code == 200
            assert "sk-test-secret" not in state_resp.text
            assert _as_dict(state_resp.json())["revision"] == 1

            history_resp = await api.get(f"/session/{sid}/history")
            assert history_resp.status_code == 200
            assert "sk-test-secret" not in history_resp.text

    assert len(captured_requests) >= 3
    for call in captured_requests:
        assert call.url == "https://api.deepseek.com/chat/completions"
        assert call.headers.get("authorization") == "Bearer sk-test-secret"
        assert call.body.get("model") == "deepseek-v4-flash"
