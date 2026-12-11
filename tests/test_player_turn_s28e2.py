"""End-to-end player turn orchestration tests (S28e2).

The former turn hooks are seams (docs/design/plugin-seams.md): `turn.moods`,
`turn.candidate`, `turn.committed` and `turn.present.output`; tests install stand-in
wrappers there the way a Plugins 2 wrap would.
"""

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import httpx
import pytest
from test_character_queue_and_suggestions import _caller, _snap
from test_compaction_manual import SID
from test_compaction_restore import Harness
from test_director_beat import _make_state
from test_llm_exchange_connections import Bytes
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.runtime.config.application.contracts import (
    AutoEventPolicy,
    AutonomousBeatLimit,
    Probability,
    RecentTurnCount,
    ThresholdPercent,
)
from backend_logic.runtime.config.providers.contracts import SentenceCount, TokenCount, WordCount
from backend_logic.sessions.compaction.prepare.contracts import Compacted
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.history import HistoryRecord, InputHistory, InputRecord
from backend_logic.sessions.turn.candidate import run as turn_candidate
from backend_logic.sessions.turn.committed import run as turn_committed
from backend_logic.sessions.turn.execute.contracts import (
    EffectiveInputView,
    TurnBeat,
    TurnResult,
    TurnSettings,
)
from backend_logic.sessions.turn.execute.contracts import Input as ExecuteInput
from backend_logic.sessions.turn.execute.run import run as execute_turn
from backend_logic.sessions.turn.input.contracts import InputTexts, Submission
from backend_logic.sessions.turn.moods import run as turn_moods
from backend_logic.sessions.turn.moods.contracts import Input as MoodsInput
from backend_logic.sessions.turn.present.output import run as turn_output
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.perspective import PersonView, Perspective
from backend_logic.world.fronts.resolution.contracts import StopReason
from backend_logic.world.scene.contracts import Scene

# Explicit per-test configuration snapshot: TurnSettings has no role defaults.
SETTINGS = TurnSettings(
    narrator_max_tokens=TokenCount(2048),
    character_max_tokens=TokenCount(1024),
    summarizer_max_tokens=TokenCount(1024),
    context_max=TokenCount(524288),
    narrator_min_words=WordCount(150),
    character_max_sentences=SentenceCount(3),
    language="",
    automatic_compaction_enabled=False,
    automatic_compaction_threshold_percent=ThresholdPercent(75),
    compaction_keep_recent_turns=RecentTurnCount(8),
    disposition_feedback_enabled=False,
    watcher_enabled=False,
    roteiro_enabled=False,
    character_roteiro_alignment_enabled=False,
    auto_events=AutoEventPolicy(False, Probability(0.05), Probability(0.12), Probability(0.85)),
    autonomous_burst_max_beats=AutonomousBeatLimit(1),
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


def _rt_store(tmp_path: Path, name: str = "rt") -> Store:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    return Store(root)


def _clock() -> str:
    return "2026-01-01T00:00:00+00:00"


def _operation_id() -> str:
    # The turn retains its presentation under this id (`presentation.retry`).
    return "0" * 32


def _new_op() -> str:
    return "a" * 32


def _setup_state(run: Harness, *, history_turns: int = 0) -> SessionState:
    state = _make_state(run)
    state.characters = {
        ActorId("C1"): Character(
            Mind("Ana", "SECRET-PERS-ANA", ["SECRET-KNOW-ANA"], "calm"),
            Body("Ana", "tall", "wool cloak"),
        ),
        ActorId("C2"): Character(
            Mind("Bruno", "SECRET-PERS-BRUNO", ["SECRET-KNOW-BRUNO"], "alert"),
            Body("Bruno", "stocky", "leather vest"),
        ),
        ActorId("C3"): Character(
            Mind("Caio", "SECRET-PERS-CAIO", ["SECRET-KNOW-CAIO"], "relaxed"),
            Body("Caio", "lean", "linen shirt"),
        ),
    }
    state.scene = Scene(
        location="A wooden tavern.",
        time_of_day="evening",
        present_characters=[ActorId("C1"), ActorId("C2"), ActorId("C3"), "Player"],
        physical_facts={"lighting": "candlelight"},
        zones={},
        positions={},
    )
    state.character_perspectives = {
        ActorId("C1"): Perspective(
            history_turns,
            history_turns,
            {
                ActorId("C2"): PersonView("Bruno", "the man in leather", 0),
                ActorId("C3"): PersonView(None, "um estranho", 0),
            },
            [],
            "",
            0,
        ),
        ActorId("C2"): Perspective(
            history_turns,
            history_turns,
            {
                ActorId("C1"): PersonView("Ana", "the woman in the cloak", 0),
                ActorId("C3"): PersonView("Caio", "the man in linen", 0),
            },
            [],
            "",
            0,
        ),
        ActorId("C3"): Perspective(
            history_turns,
            history_turns,
            {
                ActorId("C1"): PersonView("Ana", "the woman in the cloak", 0),
                ActorId("C2"): PersonView("Bruno", "the man in leather", 0),
            },
            [],
            "",
            0,
        ),
    }
    state.revision = 0
    state.turns_since_injected_event = 0
    if history_turns == 0:
        state.history = InputHistory(compacted_through=0, inputs=[])
    else:
        snap = _snap(state)
        long_text = (
            "Ana e Bruno conversam longamente junto ao balcao sobre os suprimentos da viagem "
            "enquanto a chuva cai forte sobre o telhado da taverna antiga. "
        ) * 12
        state.history = InputHistory(
            compacted_through=0,
            inputs=[
                InputRecord(
                    turn,
                    snap,
                    None,
                    [
                        HistoryRecord(
                            ActorId("C1"),
                            f"Turno {turn}: {long_text}",
                            "speech",
                            False,
                            None,
                            "zone",
                        ),
                        HistoryRecord(
                            ActorId("C2"),
                            f"Resposta {turn}: {long_text}",
                            "speech",
                            False,
                            None,
                            "zone",
                        ),
                    ],
                )
                for turn in range(1, history_turns + 1)
            ],
        )
    return state


def _narrator_payload(
    *,
    next_speakers: list[JsonValue] | None = None,
    mood_updates: dict[str, JsonValue] | None = None,
    perception_events: list[JsonValue] | None = None,
) -> JsonValue:
    return {
        "scene_blocking": {
            "character_zones": {"Ana": "hearth", "Bruno": "doorway", "Caio": "bar"},
            "action_location": "tavern main hall",
            "spatial_constraints": ["wooden counter"],
            "destination_reachable_this_beat": True,
        },
        "next_speakers": ["Bruno"] if next_speakers is None else next_speakers,
        "perception_events": (
            [
                {
                    "event_kind": "observation",
                    "subject_id": "Ana",
                    "content": "Ana olha para Bruno com atencao.",
                    "witness_ids": ["Ana", "Bruno", "Caio"],
                }
            ]
            if perception_events is None
            else perception_events
        ),
        "scene_update": None,
        "mood_updates": mood_updates,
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


def _suffixed(text: str, suffix: str) -> str:
    return f"{text}{suffix}" if text.strip() else text


@dataclass
class _RecordingOutput:
    """A wrapper at `turn.present.output`, the former engine.output for "turn"."""

    suffix: str
    hook_order: list[str]

    async def run(self, initial: TurnResult) -> TurnResult:
        self.hook_order.append("engine.output")
        view = initial.effective_input
        return replace(
            initial,
            narration=_suffixed(initial.narration, self.suffix),
            beats=[
                TurnBeat(
                    _suffixed(beat.narration, self.suffix),
                    beat.character_responses,
                    beat.next_speakers,
                    beat.turn_number,
                )
                for beat in initial.beats
            ],
            effective_input=None
            if view is None
            else EffectiveInputView(
                *(_suffixed(text, self.suffix) for text in (view.speech, view.thought, view.action))
            ),
        )


async def test_validation_errors_and_missing_session(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _setup_state(run)
    run.write(state)

    wire_calls = 0

    def handle(_req: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return _json_reply({})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        call = _caller(runtime_for(_rt_store(tmp_path), client))

        # 1a: empty submission
        with pytest.raises(ValueError):
            await execute_turn(
                ExecuteInput(
                    SessionId(SID),
                    Submission(InputTexts("", "", "", ""), None, False, None, None),
                    SETTINGS,
                ),
                store=run.store,
                locks=run.locks,
                call=call,
                clock=_clock,
                new_operation_id=_operation_id,
            )

        # 1b: skip with speech
        with pytest.raises(ValueError):
            await execute_turn(
                ExecuteInput(
                    SessionId(SID),
                    Submission(InputTexts("Oi", "", "", ""), None, True, None, None),
                    SETTINGS,
                ),
                store=run.store,
                locks=run.locks,
                call=call,
                clock=_clock,
                new_operation_id=_operation_id,
            )

        # 1c: missing session
        with pytest.raises(SessionNotFoundError):
            await execute_turn(
                ExecuteInput(
                    SessionId("missing-s28e2"),
                    Submission(InputTexts("Oi", "", "", ""), None, False, None, None),
                    SETTINGS,
                ),
                store=run.store,
                locks=run.locks,
                call=call,
                clock=_clock,
                new_operation_id=_operation_id,
            )

    assert wire_calls == 0


async def test_happy_turn_end_to_end_publish_and_reader_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path)
    state = _setup_state(run)
    run.write(state)

    wire_schemas: list[str] = []

    def handle(req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        wire_schemas.append(schema)
        if schema == "narrator_turn":
            return _json_reply(
                _narrator_payload(
                    next_speakers=["Bruno"],
                    mood_updates={"Bruno": "suspicious"},
                    perception_events=[
                        {
                            "event_kind": "observation",
                            "subject_id": "Ana",
                            "content": "Ana cumprimenta Bruno junto ao balcao.",
                            "witness_ids": ["Ana", "Bruno", "Caio"],
                        }
                    ],
                )
            )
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

    hook_order: list[str] = []
    after_commit_revision: list[int] = []
    core_moods = turn_moods.run

    async def on_narrator_result(initial: MoodsInput) -> SessionState:
        hook_order.append("narrator.result")
        return await core_moods(initial)

    async def on_before_commit(cur_state: SessionState) -> SessionState:
        hook_order.append("turn.before_commit")
        assert cur_state.revision == 0  # The single advance happens after this seam.
        return cur_state

    async def on_after_commit(cur_state: SessionState) -> None:
        hook_order.append("turn.after_commit")
        assert run.locks.session(cur_state.session_id).locked()
        after_commit_revision.append(run.read().revision)
        # A detached copy: this change is neither saved nor presented.
        cur_state.characters.pop(ActorId("C2"))

    monkeypatch.setattr(turn_moods, "run", on_narrator_result)
    monkeypatch.setattr(turn_candidate, "run", on_before_commit)
    monkeypatch.setattr(turn_committed, "run", on_after_commit)
    monkeypatch.setattr(turn_output, "run", _RecordingOutput(" [engine-out]", hook_order).run)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result: TurnResult = await execute_turn(
            ExecuteInput(
                SessionId(SID),
                Submission(
                    InputTexts("Boa noite, Bruno.", "Preciso observar o estranho.", "", ""),
                    None,
                    False,
                    None,
                    None,
                ),
                SETTINGS,
            ),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime_for(_rt_store(tmp_path), client)),
            clock=_clock,
            new_operation_id=_operation_id,
        )

    assert wire_schemas == ["narrator_turn", "prose_narration", "character_response"]

    reloaded = run.read()
    assert reloaded.revision == 1
    assert reloaded.turns_since_injected_event == 1
    assert reloaded.characters[ActorId("C2")].mind.current_mood == "suspicious"

    assert hook_order == [
        "narrator.result",
        "turn.before_commit",
        "turn.after_commit",
        "engine.output",
    ]
    assert after_commit_revision == [1]

    assert result.turn_number == 1
    assert result.next_speakers == [ActorId("C2")]
    assert len(result.character_responses) == 1
    assert result.character_responses[0].character_id == ActorId("C2")
    assert ActorId("C2") in reloaded.characters
    assert result.character_responses[0].thought is None
    assert "SECRET-THOUGHT-BRUNO-PRIVATE" not in repr(result)
    assert result.narration.endswith(" [engine-out]")
    # The output seam receives the whole projected result, effective_input included.
    assert result.effective_input == EffectiveInputView(
        "Boa noite, Bruno. [engine-out]", "Preciso observar o estranho. [engine-out]", ""
    )
    assert result.burst_stop_reason == StopReason.BUDGET_REACHED
    assert len(result.beats) == 1 and result.beats[0].narration == result.narration


async def test_late_hook_mutation_rejected_without_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path)
    state = _setup_state(run)
    run.write(state)

    def handle(req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        if schema == "narrator_turn":
            return _json_reply(_narrator_payload())
        if schema == "prose_narration":
            return _json_reply({"narration": "A taverna permanece silenciosa."})
        if schema == "character_response":
            return _json_reply({"speech": "Entendido.", "thought": None, "action_intent": None})
        return httpx.Response(400, json={"error": f"unexpected schema: {schema}"})

    after_commit_called = False

    async def mutating_before_commit(cur_state: SessionState) -> SessionState:
        cur_state.front_state.revision += 1
        return cur_state

    async def on_after_commit(_cur_state: SessionState) -> None:
        nonlocal after_commit_called
        after_commit_called = True

    monkeypatch.setattr(turn_candidate, "run", mutating_before_commit)
    monkeypatch.setattr(turn_committed, "run", on_after_commit)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ValueError, match="pre-commit stage mutated admitted protected state"):
            await execute_turn(
                ExecuteInput(
                    SessionId(SID),
                    Submission(InputTexts("Boa noite.", "", "", ""), None, False, None, None),
                    SETTINGS,
                ),
                store=run.store,
                locks=run.locks,
                call=_caller(runtime_for(_rt_store(tmp_path), client)),
                clock=_clock,
                new_operation_id=_operation_id,
            )

    reloaded = run.read()
    assert reloaded.revision == 0
    assert after_commit_called is False


async def test_whisper_turn_privacy_and_automatic_compaction_trigger(tmp_path: Path) -> None:
    # 4a: whisper turn scopes Bruno's speech to [C2] and keeps thought audience None.
    case4a_dir = tmp_path / "case4a"
    case4a_dir.mkdir()
    run_a = Harness(case4a_dir)
    state_a = _setup_state(run_a)
    run_a.write(state_a)

    def handle_a(req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        if schema == "narrator_turn":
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
                )
            )
        if schema == "prose_narration":
            return _json_reply({"narration": "Ana inclina-se na direcao de Bruno."})
        if schema == "character_response":
            return _json_reply(
                {
                    "speech": "Certo, vou usar o sinal combinado.",
                    "thought": "Melhor nao chamar atencao de Caio.",
                    "action_intent": None,
                }
            )
        return httpx.Response(400, json={"error": f"unexpected schema: {schema}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_a)) as client:
        await execute_turn(
            ExecuteInput(
                SessionId(SID),
                Submission(InputTexts("Use CODIGO77.", "", "", ""), None, False, ("C2",), None),
                SETTINGS,
            ),
            store=run_a.store,
            locks=run_a.locks,
            call=_caller(runtime_for(_rt_store(tmp_path, "rt_a"), client)),
            clock=_clock,
            new_operation_id=_operation_id,
        )

    saved_a = run_a.read()
    c2_records = [r for r in saved_a.history.inputs[-1].records if r.speaker == ActorId("C2")]
    c2_speech = [r for r in c2_records if r.content_type == "speech"]
    c2_thought = [r for r in c2_records if r.content_type == "thought"]
    assert len(c2_speech) == 1
    assert c2_speech[0].audience == [ActorId("C2")]
    assert c2_speech[0].audience_origin == "whisper"
    assert len(c2_thought) == 1
    assert c2_thought[0].audience is None

    # 4b: automatic compaction triggers before narrator/prose/character when threshold exceeded.
    case4b_dir = tmp_path / "case4b"
    case4b_dir.mkdir()
    run_b = Harness(case4b_dir)
    state_b = _setup_state(run_b, history_turns=10)
    run_b.write(state_b)

    wire_schemas_b: list[str] = []

    def handle_b(req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        wire_schemas_b.append(schema)
        if schema == "summarizer_output":
            return _json_reply({"story_summary": "Resumo consolidado dos turnos anteriores."})
        if schema == "narrator_turn":
            return _json_reply(_narrator_payload(next_speakers=["Bruno"]))
        if schema == "prose_narration":
            return _json_reply({"narration": "A conversa continua junto ao balcao."})
        if schema == "character_response":
            return _json_reply(
                {"speech": "Seguimos com o plano.", "thought": None, "action_intent": None}
            )
        return httpx.Response(400, json={"error": f"unexpected schema: {schema}"})

    settings_b = replace(
        SETTINGS,
        automatic_compaction_enabled=True,
        automatic_compaction_threshold_percent=ThresholdPercent(1),
        context_max=TokenCount(2048),
        compaction_keep_recent_turns=RecentTurnCount(4),
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_b)) as client:
        result_b = await execute_turn(
            ExecuteInput(
                SessionId(SID),
                Submission(InputTexts("Vamos continuar.", "", "", ""), None, False, None, None),
                settings_b,
            ),
            store=run_b.store,
            locks=run_b.locks,
            call=_caller(runtime_for(_rt_store(tmp_path, "rt_b"), client)),
            clock=_clock,
            new_operation_id=_operation_id,
        )

    assert wire_schemas_b == [
        "summarizer_output",
        "narrator_turn",
        "prose_narration",
        "character_response",
    ]
    assert isinstance(result_b.automatic_compaction, Compacted)
    saved_b = run_b.read()
    assert len(saved_b.compaction_stack) == 1
    assert saved_b.story_summary == "Resumo consolidado dos turnos anteriores."
