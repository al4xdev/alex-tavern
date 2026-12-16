"""Auxiliary turn subsystems tests (S28e1)."""

import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import httpx
import pytest
from test_character_queue_and_suggestions import _caller, _snap
from test_compaction_restore import Harness
from test_director_beat import _make_state
from test_llm_exchange_connections import Bytes
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.roles.alignment.impulse.contracts import SCHEMA_NAME as ALIGNMENT_SCHEMA
from backend_logic.roles.alignment.impulse.contracts import Input as AlignmentInput
from backend_logic.roles.alignment.impulse.pipeline import render_impulse
from backend_logic.roles.alignment.impulse.run import run as alignment_impulse
from backend_logic.roles.director.planning.roteiro.contracts import SCHEMA_NAME as ROTEIRO_SCHEMA
from backend_logic.roles.director.planning.roteiro.contracts import DecisionAction
from backend_logic.roles.director.planning.roteiro.contracts import Input as RoteiroInput
from backend_logic.roles.director.planning.roteiro.run import run as plan_roteiro
from backend_logic.roles.disposition.appraise.contracts import SCHEMA_NAME as DISPOSITION_SCHEMA
from backend_logic.roles.disposition.appraise.contracts import Input as DispositionInput
from backend_logic.roles.disposition.appraise.run import run as appraise_disposition
from backend_logic.roles.perspective.ensure.contracts import (
    MEMORY_KEEP_RAW_TAIL,
    MEMORY_REVISION_TRIGGER,
)
from backend_logic.roles.perspective.ensure.contracts import Input as PerspectiveInput
from backend_logic.roles.perspective.ensure.run import run as ensure_perspective
from backend_logic.roles.watcher.audit.contracts import Input as AuditInput
from backend_logic.roles.watcher.audit.run import run as watcher_audit
from backend_logic.roles.watcher.recover.contracts import SCHEMA_NAME as RECOVER_SCHEMA
from backend_logic.roles.watcher.recover.contracts import Input as RecoverInput
from backend_logic.roles.watcher.recover.run import run as watcher_recover
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.history import HistoryRecord, InputRecord
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.perspective import PersonView
from backend_logic.world.direction.contracts import Act, Direction
from backend_logic.world.fronts.contracts import FrontBeat, FrontState, NarrativeFront


def _json_reply(payload: JsonValue) -> httpx.Response:
    body: JsonValue = {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
    }
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


def _request_payload(request: httpx.Request) -> dict[str, object]:
    return cast(dict[str, object], json.loads(request.content.decode()))


def _schema_name(payload: dict[str, object]) -> str:
    fmt = cast(dict[str, object], payload.get("response_format", {}))
    js = cast(dict[str, object], fmt.get("json_schema", {}))
    return str(js.get("name", ""))


def _prompt_text(payload: dict[str, object]) -> str:
    messages = cast(list[dict[str, object]], payload.get("messages", []))
    return "\n".join(str(m.get("content", "")) for m in messages)


def _setup_state(tmp_path: Path) -> SessionState:
    run = Harness(tmp_path)
    state = _make_state(run)
    state.characters = {
        ActorId("C1"): Character(
            Mind("Ana", "observant", [], "calm"),
            Body("Ana", "tall", "wool cloak"),
        ),
        ActorId("C2"): Character(
            Mind("Bruno", "knows Ana from the road", ["Ana travels north"], "alert"),
            Body("Bruno", "stocky", "leather vest"),
        ),
        ActorId("C3"): Character(
            Mind("Caio", "guarded", [], "relaxed"),
            Body("Caio", "lean", "linen shirt"),
        ),
        ActorId("C4"): Character(
            Mind("Dina", "watchful", [], "calm"),
            Body("Dina", "lithe", "dark shawl"),
        ),
    }
    state.scene.present_characters = [
        ActorId("C1"),
        ActorId("C2"),
        ActorId("C3"),
        ActorId("C4"),
        "Player",
    ]
    state.character_perspectives = {}
    state.history.inputs = []
    return state


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


def _rt(tmp_path: Path, name: str) -> Store:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    return Store(root)


@pytest.mark.asyncio
async def test_perspective_initialize_identity_update_and_memory_revision(
    tmp_path: Path,
) -> None:
    state = _setup_state(tmp_path)
    state.history.inputs.append(
        InputRecord(
            1,
            _snap(state),
            None,
            [HistoryRecord(ActorId("C1"), "Boa noite a todos.", "speech", False, None, "zone")],
        )
    )
    requests: list[dict[str, object]] = []
    replies: list[JsonValue] = [
        {
            "people": [
                {"actor_ref": "Ana", "known_name": "Ana", "reference": "Ana, a viajante"},
                {"actor_ref": "Caio", "known_name": None, "reference": "o homem no balcão"},
                {"actor_ref": "Dina", "known_name": None, "reference": "a mulher de xale"},
            ]
        },
        {
            "people": [
                {"actor_ref": "Caio", "known_name": "Caio", "reference": "Caio"},
                {"actor_ref": "Dina", "known_name": "Dina", "reference": "Dina"},
            ]
        },
        {"memory_summary": "Lembro-me de Ana e Caio na taverna."},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(_request_payload(request))
        return _json_reply(replies.pop(0))

    runtime = runtime_for(_rt(tmp_path, "rt_p"), _client(handler))
    call = _caller(runtime)

    # 1a: initialize perspective + deterministic memory capture
    out_init = await ensure_perspective(
        PerspectiveInput(state, ActorId("C2"), 1, TokenCount(12288), TokenCount(2048)), call=call
    )
    assert len(requests) == 1
    assert _schema_name(requests[0]) == "perspective_identity"
    # Ref perspective.py:249: max(4096, max_tokens_character).
    assert requests[0]["max_tokens"] == 12288
    assert out_init.initialized is True
    assert out_init.identity_updated is False
    assert out_init.memory_revised is False
    persp = state.character_perspectives[ActorId("C2")]
    assert persp.people[ActorId("C1")].known_name == "Ana"
    assert persp.people[ActorId("C3")].known_name is None
    assert persp.memory_through_turn == 1
    assert len(persp.recent_memory) == 1

    # 1b: identity update with evidence gate (C3 promoted, C4 stays None)
    state.history.inputs.append(
        InputRecord(
            2,
            _snap(state),
            None,
            [
                HistoryRecord(
                    ActorId("C3"),
                    "Meu nome é Caio, pode confiar.",
                    "speech",
                    False,
                    None,
                    "zone",
                )
            ],
        )
    )
    out_upd = await ensure_perspective(
        PerspectiveInput(state, ActorId("C2"), 2, TokenCount(1024), TokenCount(2048)), call=call
    )
    assert len(requests) == 2
    assert _schema_name(requests[1]) == "perspective_identity"
    # Ref perspective.py:350 floors a smaller character budget at 4096.
    assert requests[1]["max_tokens"] == 4096
    assert out_upd.initialized is False
    assert out_upd.identity_updated is True
    assert persp.people[ActorId("C3")].known_name == "Caio"
    assert persp.people[ActorId("C4")].known_name is None

    # 1c: memory revision when recent_memory reaches MEMORY_REVISION_TRIGGER
    persp.people[ActorId("C4")] = PersonView("Dina", "Dina", 2)
    persp.recent_memory = [f"T{i} algo aconteceu." for i in range(1, MEMORY_REVISION_TRIGGER + 1)]
    out_mem = await ensure_perspective(
        PerspectiveInput(state, ActorId("C2"), 3, TokenCount(12288), TokenCount(2048)), call=call
    )
    assert len(requests) == 3
    assert _schema_name(requests[2]) == "memory_revision"
    # Ref perspective.py:530: memory revision uses summarizer_max_tokens.
    assert requests[2]["max_tokens"] == 2048
    assert out_mem.memory_revised is True
    assert persp.memory_summary == "Lembro-me de Ana e Caio na taverna."
    assert len(persp.recent_memory) == MEMORY_KEEP_RAW_TAIL


@pytest.mark.asyncio
async def test_disposition_feedback_witness_gate_and_gravity(tmp_path: Path) -> None:
    state = _setup_state(tmp_path)
    state.history.inputs.append(
        InputRecord(
            2,
            _snap(state),
            None,
            [
                HistoryRecord(
                    ActorId("C1"), "Eu cubro sua retaguarda.", "speech", False, None, "zone"
                ),
                HistoryRecord(
                    ActorId("C3"),
                    "Não confie nele.",
                    "speech",
                    False,
                    [ActorId("C1")],
                    "whisper",
                ),
            ],
        )
    )
    requests: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(_request_payload(request))
        return _json_reply(
            {
                "shifts": [
                    {
                        "observer": "C2",
                        "target": "C1",
                        "axis": "trust",
                        "direction": "up",
                        "intensity": "strong",
                        "evidence": "Eu cubro sua retaguarda.",
                    },
                    {
                        "observer": "C2",
                        "target": "C3",
                        "axis": "warmth",
                        "direction": "down",
                        "intensity": "strong",
                        "evidence": "Não confie nele.",
                    },
                ]
            }
        )

    runtime = runtime_for(_rt(tmp_path, "rt_d"), _client(handler))
    call = _caller(runtime)

    # 2a: disabled
    out_off = await appraise_disposition(DispositionInput(state, 2, enabled=False), call=call)
    assert out_off.ran is False
    assert len(requests) == 0
    assert state.dispositions.per_dyad == {}

    # 2b: enabled, witness gate + integration + gravity
    out_on = await appraise_disposition(DispositionInput(state, 2, enabled=True), call=call)
    assert out_on.ran is True
    assert len(requests) == 1
    assert _schema_name(requests[0]) == DISPOSITION_SCHEMA
    prompt = _prompt_text(requests[0])
    assert "Player" not in prompt
    assert "0.5" not in prompt
    assert "0.665" not in prompt

    c2_dyads = state.dispositions.per_dyad[ActorId("C2")]
    assert ActorId("C1") in c2_dyads
    assert ActorId("C3") not in c2_dyads
    assert c2_dyads[ActorId("C1")]["trust"].value == pytest.approx(0.665)
    assert c2_dyads[ActorId("C1")]["warmth"].value == pytest.approx(0.5)


@pytest.mark.asyncio
async def test_watcher_audit_and_recovery_ladder(tmp_path: Path) -> None:
    state = _setup_state(tmp_path)
    state.history.inputs.append(
        InputRecord(
            1,
            _snap(state),
            None,
            [HistoryRecord(ActorId("C1"), "Silêncio.", "speech", False, None, "zone")],
        )
    )
    requests: list[dict[str, object]] = []
    replies: list[JsonValue] = [
        {"categories": [], "evidence": ""},
        {"categories": ["decision_taken"], "evidence": "Ana decidiu partir."},
        {
            "source_thread": "silêncio tenso",
            "target_state": "todos olham para a porta",
            "event_now": "Um copo cai no balcão.",
            "expected_delta": "quebra o impasse",
            "refractory_turns": 3,
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(_request_payload(request))
        return _json_reply(replies.pop(0))

    runtime = runtime_for(_rt(tmp_path, "rt_w"), _client(handler))
    call = _caller(runtime)

    # 3a: disabled
    audit_off = await watcher_audit(AuditInput(state, 1, enabled=False), call=call)
    rec_off = await watcher_recover(RecoverInput(state, 1, enabled=False), call=call)
    assert audit_off.ran is False
    assert rec_off.event_now is None
    assert len(requests) == 0

    # 3b: quiet -> active -> allow_silence -> causal_disruption
    await watcher_audit(AuditInput(state, 1, enabled=True), call=call)
    assert state.watcher.quiet_turns == 1

    await watcher_audit(AuditInput(state, 2, enabled=True), call=call)
    assert state.watcher.quiet_turns == 0
    assert state.watcher.silence_spent is False

    state.watcher.quiet_turns = 2
    state.narrative_tick = 3
    state.watcher.last_intervention_tick = 0
    state.watcher.silence_spent = False
    rec_silence = await watcher_recover(RecoverInput(state, 3, enabled=True), call=call)
    assert rec_silence.rung == "allow_silence"
    assert rec_silence.event_now is None
    assert state.watcher.silence_spent is True
    assert len(requests) == 2

    rec_causal = await watcher_recover(RecoverInput(state, 4, enabled=True), call=call)
    assert rec_causal.rung == "causal_disruption"
    assert len(requests) == 3
    assert _schema_name(requests[2]) == RECOVER_SCHEMA
    assert rec_causal.event_now == "Um copo cai no balcão."
    assert state.watcher.last_intervention_tick == 3
    assert state.watcher.quiet_turns == 0
    assert state.watcher.silence_spent is False


@pytest.mark.asyncio
async def test_alignment_impulse_flags_and_agency_lock(tmp_path: Path) -> None:
    state = _setup_state(tmp_path)
    state.control = replace(state.control, controlled_character_id=ActorId("C1"))
    state.direction = Direction(
        "Segredo na taverna",
        [Act("a1", "Investigar", "Chave achada", 0, "")],
        0,
        0,
    )
    state.front_state = FrontState(
        1,
        [
            NarrativeFront(
                "f1",
                "Frente do Cofre",
                "Tensão no salão",
                [ActorId("C1"), ActorId("C2")],
                "active",
                [],
                [
                    FrontBeat(
                        "b1",
                        "SECRET-BEAT-OBJECTIVE",
                        "Porta aberta",
                        "active",
                        [],
                        0,
                        4,
                        [],
                        [],
                        "",
                        [],
                    )
                ],
            )
        ],
        [],
        [],
        None,
    )
    requests: list[dict[str, object]] = []
    replies: list[JsonValue] = [{"impulse": "bold"}, {"impulse": "none"}]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(_request_payload(request))
        return _json_reply(replies.pop(0))

    runtime = runtime_for(_rt(tmp_path, "rt_a"), _client(handler))
    call = _caller(runtime)

    # Flags off -> ""
    off_out = await alignment_impulse(
        AlignmentInput(state, ActorId("C2"), 1, roteiro_enabled=False, alignment_enabled=False),
        call=call,
    )
    assert off_out.rendered == ""
    assert len(requests) == 0

    # Flags on + controlled character C1 -> "" (agency lock)
    lock_out = await alignment_impulse(
        AlignmentInput(state, ActorId("C1"), 1, roteiro_enabled=True, alignment_enabled=True),
        call=call,
    )
    assert lock_out.rendered == ""
    assert len(requests) == 0

    # Flags on + NPC C2 -> bold then none
    bold_out = await alignment_impulse(
        AlignmentInput(state, ActorId("C2"), 1, roteiro_enabled=True, alignment_enabled=True),
        call=call,
    )
    assert len(requests) == 1
    assert _schema_name(requests[0]) == ALIGNMENT_SCHEMA
    assert bold_out.rendered == render_impulse("bold")
    assert "SECRET-BEAT-OBJECTIVE" not in bold_out.rendered

    none_out = await alignment_impulse(
        AlignmentInput(state, ActorId("C2"), 2, roteiro_enabled=True, alignment_enabled=True),
        call=call,
    )
    assert len(requests) == 2
    assert none_out.rendered == ""


def _empty_operations() -> dict[str, JsonValue]:
    return {
        "create": [],
        "update": [],
        "reassign": [],
        "suspend": [],
        "resume": [],
        "close": [],
        "complete": [],
        "abandon": [],
        "replace": [],
        "redistribute": [],
        "decision_dispositions": [],
    }


@pytest.mark.asyncio
async def test_roteiro_maintain_and_finalize_planning(tmp_path: Path) -> None:
    state = _setup_state(tmp_path)
    state.direction = None
    state.front_state = FrontState(0, [], [], [], None)

    requests: list[dict[str, object]] = []
    compile_ops = _empty_operations()
    compile_ops["create"] = [
        {
            "label": "Frente da Taverna",
            "situation": "Clima tenso",
            "status": "active",
            "fact_refs": [],
            "participants": ["Ana", "Bruno"],
            "beat": {
                "objective": "Confrontar o mensageiro",
                "exit_condition": "Carta revelada",
                "budget_resolutions": 4,
                "physical_conditions": [],
            },
        }
    ]
    replies: list[JsonValue] = [
        {
            "expected_front_revision": 0,
            "operations": compile_ops,
            "global_plan": {
                "premise": "Mistério na taverna",
                "acts": [
                    {
                        "summary": "Descoberta inicial",
                        "exit_condition": "Pista encontrada",
                        "duration_ticks": 0,
                        "world_event": "",
                    }
                ],
            },
            "act_completed": False,
            "act_evidence_refs": [],
        },
        {
            "expected_front_revision": 1,
            "operations": _empty_operations(),
            "global_plan": None,
            "act_completed": False,
            "act_evidence_refs": [],
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(_request_payload(request))
        return _json_reply(replies.pop(0))

    runtime = runtime_for(_rt(tmp_path, "rt_r"), _client(handler))
    call = _caller(runtime)

    decisions: list[tuple[DecisionAction, int]] = []

    def sink(
        _session_id: SessionId,
        _turn_number: int,
        action: DecisionAction,
        _reason: str,
        _front_ids: tuple[str, ...],
        front_revision: int,
        _evidence_event_ids: tuple[str, ...],
    ) -> None:
        decisions.append((action, front_revision))

    # 5a: disabled
    out_off = await plan_roteiro(
        RoteiroInput(state, 1, "maintain", roteiro_enabled=False),
        call=call,
        on_decision=sink,
    )
    assert out_off.ran is False
    assert out_off.due_event is None
    assert len(requests) == 0

    # 5b: compile
    out_compile = await plan_roteiro(
        RoteiroInput(state, 1, "maintain", roteiro_enabled=True),
        call=call,
        on_decision=sink,
    )
    assert len(requests) == 1
    assert _schema_name(requests[0]) == ROTEIRO_SCHEMA
    assert out_compile.ran is True
    assert out_compile.due_event is None
    assert state.front_state.revision == 1
    assert len(state.front_state.fronts) == 1
    assert decisions[-1] == ("compile", 1)

    # 5c: finalize with empty operations -> action="resolve_front", revision stays 1
    out_final = await plan_roteiro(
        RoteiroInput(state, 1, "finalize", roteiro_enabled=True),
        call=call,
        on_decision=sink,
    )
    assert len(requests) == 2
    assert _schema_name(requests[1]) == ROTEIRO_SCHEMA
    assert out_final.ran is True
    assert decisions[-1] == ("resolve_front", 1)
    assert state.front_state.revision == 1
