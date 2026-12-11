"""Character agent, speaker queue, speech intents, and suggest_actions tests (S28d + S25b)."""

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from test_compaction_manual import SID
from test_compaction_restore import Harness
from test_director_beat import _make_state
from test_llm_exchange_connections import Bytes
from test_runtime_binding_connections import Sink, Store, runtime_for

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.roles.character.act import run as acting
from backend_logic.roles.character.act.contracts import (
    PHYSICAL_ACTION_CORRECTION,
    REPETITION_CORRECTION,
    WHISPER_LEAK_CORRECTION,
    CharacterOutput,
    ModelCall,
    PromptInput,
    WhisperGuardOutcome,
    WhisperGuardSink,
)
from backend_logic.roles.character.act.contracts import Input as ActInput
from backend_logic.roles.character.act.run import run as character_act
from backend_logic.roles.suggest.moves import run as suggesting_moves
from backend_logic.roles.suggest.moves.contracts import ALTERNATIVES_INSTRUCTION, SuggestedMove
from backend_logic.roles.suggest.moves.contracts import Input as MovesInput
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.runtime.config.active.request.contracts import RequestDefaults
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as model
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.presentation.contracts import MoveSuggestion, SuggestionsPayload
from backend_logic.sessions.presentation.present.suggestions import run as presenting_suggestions
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.history import (
    HistoryRecord,
    InputHistory,
    InputRecord,
    UndoSnapshot,
)
from backend_logic.sessions.suggest.actions.contracts import Input as SuggestActionsInput
from backend_logic.sessions.suggest.actions.run import run as suggesting_actions
from backend_logic.sessions.turn.speakers.contracts import (
    Input as SpeakersInput,
)
from backend_logic.sessions.turn.speakers.contracts import (
    SpeechDropReason,
)
from backend_logic.sessions.turn.speakers.pipeline import (
    Pipe as SpeakersPipe,
)
from backend_logic.sessions.turn.speakers.pipeline import (
    callable_speakers,
)
from backend_logic.sessions.turn.speakers.run import run as running_speakers
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.disposition import Disposition, Dispositions
from backend_logic.world.characters.perspective import PersonView, Perspective
from backend_logic.world.perception.scope.contracts import ScopedEvent, SourceIndex
from backend_logic.world.scene.contracts import Scene


def _caller(
    runtime: RuntimeState,
    *,
    language: str | None = None,
) -> ModelCall:
    binding = capture(runtime)
    if language is not None:
        defaults = RequestDefaults(
            replace(
                binding.defaults,
                application=replace(binding.defaults.application, language=language),
            )
        )
        binding = replace(binding, defaults=defaults)

    async def sleep(_delay: float) -> None:
        return None

    async def call(request: ModelInput) -> CallOutput:
        return await model(request, binding=binding, sleep=sleep)

    return call


def _rt_store(tmp_path: Path) -> Store:
    root = tmp_path / "rt"
    root.mkdir(parents=True, exist_ok=True)
    return Store(root)


def _snap(state: SessionState) -> UndoSnapshot:
    return UndoSnapshot(
        deepcopy(state.scene),
        0,
        {cid: deepcopy(c.body) for cid, c in state.characters.items()},
        {cid: c.mind.current_mood for cid, c in state.characters.items()},
        {},
        deepcopy(state.dispositions),
        0,
        None,
        deepcopy(state.durable_state),
        deepcopy(state.front_state),
        [],
        deepcopy(state.watcher),
    )


def _char_reply(
    speech: str | None,
    thought: str | None,
    action_intent: str | None,
) -> httpx.Response:
    payload: JsonValue = {
        "speech": speech,
        "thought": thought,
        "action_intent": action_intent,
    }
    body: JsonValue = {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
    }
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


def _suggestions_reply(items: list[JsonValue]) -> httpx.Response:
    payload: JsonValue = {"suggestions": items}
    body: JsonValue = {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
    }
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


def _suffix_presentation(monkeypatch: pytest.MonkeyPatch, suffix: str) -> None:
    """A wrapper at the suggestions presentation seam (the former engine.output)."""

    async def present(initial: SuggestionsPayload) -> SuggestionsPayload:
        return SuggestionsPayload(
            [
                MoveSuggestion(
                    *(
                        f"{value}{suffix}" if value.strip() else value
                        for value in (item.speech, item.thought, item.action)
                    )
                )
                for item in initial.suggestions
            ]
        )

    monkeypatch.setattr(presenting_suggestions, "run", present)


def _setup_queue_state(run: Harness) -> SessionState:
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
        ActorId("C4"): Character(
            Mind("Dina", "SECRET-PERS-DINA", ["SECRET-KNOW-DINA"], "watchful"),
            Body("Dina", "lithe", "dark shawl"),
        ),
    }
    state.scene = Scene(
        "Tavern",
        "evening",
        [ActorId("C1"), ActorId("C2"), ActorId("C3"), "Player"],
        {"lighting": "dim"},
        {},
        {},
    )
    state.character_perspectives = {
        ActorId("C2"): Perspective(
            0,
            0,
            {
                ActorId("C1"): PersonView("Ana", "the woman by the hearth", 0),
                ActorId("C3"): PersonView("Caio", "the man by the bar", 0),
            },
            [],
            "",
            0,
        ),
        ActorId("C3"): Perspective(
            0,
            0,
            {
                ActorId("C1"): PersonView("Ana", "the woman by the hearth", 0),
                ActorId("C2"): PersonView("Bruno", "the man in leather", 0),
            },
            [],
            "",
            0,
        ),
    }
    state.dispositions = Dispositions(
        {
            ActorId("C2"): {
                ActorId("C1"): {
                    "trust": Disposition(0.2, 0.2, 0.0),
                    "warmth": Disposition(0.9, 0.9, 0.0),
                }
            }
        }
    )
    snap = _snap(state)
    state.history = InputHistory(
        0,
        [
            InputRecord(
                1,
                snap,
                None,
                [
                    HistoryRecord(
                        ActorId("C1"), "Ana glances across the room.", "action", False, None, "zone"
                    )
                ],
            ),
            InputRecord(2, snap, None, []),
        ],
    )
    return state


async def test_callable_speakers_sequential_queue_whisper_and_dispositions(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _setup_queue_state(run)
    assert callable_speakers(
        state, (ActorId("C2"), ActorId("C4"), ActorId("C1"), ActorId("C3"))
    ) == (ActorId("C2"),)

    events = (
        ScopedEvent(
            SourceIndex(0),
            "observation",
            ActorId("C1"),
            "Ana leans toward the counter.",
            (ActorId("C1"), ActorId("C2"), ActorId("C3")),
            3,
        ),
    )

    # Part A: queue [C2, C4, C1, C3] calls only C2 (1 wire call), no IDs or other sheets leaked.
    prompts_a: list[str] = []

    def handle_a(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        msgs = body["messages"]
        prompts_a.append(str(msgs[0]["content"]) + "\n" + str(msgs[1]["content"]))
        return _char_reply("Good evening.", "Keep steady.", None)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_a)) as client:
        runtime_a = runtime_for(_rt_store(tmp_path / "a"), client)
        out_a = await running_speakers(
            SpeakersInput(
                state,
                (ActorId("C2"), ActorId("C4"), ActorId("C1"), ActorId("C3")),
                events,
                2,
                None,
                TokenCount(256),
            ),
            call=_caller(runtime_a),
        )

    assert out_a.callable_speakers == (ActorId("C2"),)
    assert len(prompts_a) == 1
    assert [r.character_id for r in out_a.responses] == [ActorId("C2")]
    assert isinstance(runtime_a.sink, Sink)
    assert {r.observation.agent for r in runtime_a.sink.records} == {"character:Bruno"}
    for forbidden in (
        "C1",
        "C2",
        "C3",
        "C4",
        "SECRET-PERS-ANA",
        "SECRET-KNOW-ANA",
        "SECRET-PERS-CAIO",
        "SECRET-KNOW-CAIO",
        "SECRET-PERS-DINA",
        "SECRET-KNOW-DINA",
    ):
        assert forbidden not in prompts_a[0]

    # Part B: sequential public queue [C2, C3] (C2 appends before C3 runs; C3 sees speech+action).
    state_b = _setup_queue_state(run)
    prompts_b: list[tuple[str, str]] = []
    c2_appended_before_c3 = False

    def handle_b(req: httpx.Request) -> httpx.Response:
        nonlocal c2_appended_before_c3
        body = json.loads(req.content)
        msgs = body["messages"]
        sys_text = str(msgs[0]["content"])
        usr_text = str(msgs[1]["content"])
        prompts_b.append((sys_text, usr_text))
        if len(prompts_b) == 1:
            return _char_reply("I hear you clearly.", "SECRET-THOUGHT-BRUNO-ONLY", "Bruno nods.")
        recs = state_b.history.inputs[-1].records
        c2_appended_before_c3 = (
            len(recs) == 3
            and recs[0].content_type == "thought"
            and recs[1].content_type == "speech"
            and recs[2].content_type == "action"
        )
        return _char_reply("Noted.", None, None)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_b)) as client:
        runtime_b = runtime_for(_rt_store(tmp_path / "b"), client)
        await running_speakers(
            SpeakersInput(
                state_b,
                (ActorId("C2"), ActorId("C3")),
                events,
                2,
                None,
                TokenCount(256),
            ),
            call=_caller(runtime_b),
        )

    assert len(prompts_b) == 2
    assert c2_appended_before_c3 is True
    sys_c2, usr_c2 = prompts_b[0]
    sys_c3, usr_c3 = prompts_b[1]

    # C2 prompt checks: own sheet, qualitative disposition only.
    assert "SECRET-PERS-BRUNO" in sys_c2 and "SECRET-KNOW-BRUNO" in sys_c2
    assert "SECRET-PERS-CAIO" not in sys_c2 and "SECRET-KNOW-CAIO" not in sys_c2
    assert "Toward Ana: trust cauteloso, warmth afetuoso" in usr_c2
    assert "0.2" not in usr_c2 and "0.9" not in usr_c2

    # C3 prompt checks: sees C2's speech & action, never C2's private thought or sheet.
    assert "I hear you clearly." in usr_c3
    assert "Bruno nods." in usr_c3
    assert "SECRET-THOUGHT-BRUNO-ONLY" not in usr_c3
    assert "SECRET-PERS-BRUNO" not in sys_c3 and "SECRET-KNOW-BRUNO" not in sys_c3
    assert "SECRET-PERS-CAIO" in sys_c3 and "SECRET-KNOW-CAIO" in sys_c3

    # Part C: whisper turn (turn_audience=(C2,)) scopes only speech to whisper.
    state_c = _setup_queue_state(run)
    prompts_c: list[str] = []

    def handle_c(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        prompts_c.append(str(body["messages"][1]["content"]))
        if len(prompts_c) == 1:
            return _char_reply("Whispered reply.", "Private thought.", "Bruno leans in.")
        return _char_reply("I heard nothing.", None, None)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_c)) as client:
        runtime_c = runtime_for(_rt_store(tmp_path / "c"), client)
        out_c = await running_speakers(
            SpeakersInput(
                state_c,
                (ActorId("C2"), ActorId("C3")),
                events,
                2,
                (ActorId("C2"),),
                TokenCount(256),
            ),
            call=_caller(runtime_c),
        )

    assert len(prompts_c) == 2
    assert "THIS TURN IS A WHISPER" in prompts_c[0] and "Ana" in prompts_c[0]
    assert "Whispered reply." not in prompts_c[1]
    c2_recs = [r for r in out_c.records if r.speaker == ActorId("C2")]
    assert len(c2_recs) == 3
    thought_rec, speech_rec, action_rec = c2_recs
    assert thought_rec.audience is None and thought_rec.audience_origin == "zone"
    assert speech_rec.audience == [ActorId("C2")] and speech_rec.audience_origin == "whisper"
    assert action_rec.audience is None and action_rec.audience_origin == "zone"


async def test_character_guards_physical_whisper_and_repetition(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _setup_queue_state(run)
    snap = _snap(state)
    state.history = InputHistory(
        0,
        [
            InputRecord(
                1,
                snap,
                None,
                [
                    HistoryRecord(
                        ActorId("C1"),
                        "Use COBALT99.",
                        "speech",
                        False,
                        [ActorId("C2")],
                        "whisper",
                    ),
                    HistoryRecord(
                        ActorId("C2"),
                        "We must guard the northern gate before dusk falls.",
                        "speech",
                        False,
                        None,
                        "zone",
                    ),
                ],
            )
        ],
    )

    def _act_input() -> ActInput:
        return ActInput(
            PromptInput(
                character=state.characters[ActorId("C2")],
                character_id=ActorId("C2"),
                context="Ana stands nearby.",
                history=state.history,
                characters=state.characters,
                scene=state.scene,
                output_tokens=TokenCount(256),
                viewer_perspective=state.character_perspectives[ActorId("C2")],
            ),
            SessionId(SID),
            2,
            whisper_exposed=None,
        )

    # 2a: physical_action retry then deterministic promote.
    phys_prompts: list[str] = []

    def handle_phys(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        phys_prompts.append(str(body["messages"][1]["content"]))
        if len(phys_prompts) == 1:
            return _char_reply("I walk to the door. What do you want?", "Nothing.", None)
        return _char_reply("I walk to the door. Wait here.", None, None)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_phys)) as client:
        out_phys = await character_act(
            _act_input(), call=_caller(runtime_for(_rt_store(tmp_path / "p"), client))
        )
    assert len(phys_prompts) == 2
    assert PHYSICAL_ACTION_CORRECTION in phys_prompts[1]
    assert out_phys == CharacterOutput("Wait here.", None, "I walk to the door.")

    # 2b: whisper_leak retry then deterministic redact + WhisperGuardSink.
    leak_prompts: list[str] = []
    guard_events: list[tuple[ActorId, WhisperGuardOutcome, tuple[str, ...], int]] = []

    def record_guard(
        session_id: SessionId,
        turn_number: int,
        cid: ActorId,
        outcome: WhisperGuardOutcome,
        tokens: tuple[str, ...],
        attempt: int,
    ) -> None:
        assert turn_number >= 1 and session_id
        guard_events.append((cid, outcome, tokens, attempt))

    def handle_leak(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        leak_prompts.append(str(body["messages"][1]["content"]))
        return _char_reply("The secret is COBALT99.", "Stay quiet.", None)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_leak)) as client:
        out_leak = await character_act(
            _act_input(),
            call=_caller(runtime_for(_rt_store(tmp_path / "l"), client)),
            on_whisper_guard=record_guard,
        )
    assert len(leak_prompts) == 2
    assert WHISPER_LEAK_CORRECTION in leak_prompts[1]
    assert guard_events == [
        (ActorId("C2"), "retried", ("cobalt99",), 1),
        (ActorId("C2"), "redacted", ("cobalt99",), 2),
    ]
    assert out_leak.speech == "The secret is [indistinct]."

    # 2c: repetition retry then deterministic drop of echoed speech while keeping thought.
    rep_prompts: list[str] = []

    def handle_rep(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        rep_prompts.append(str(body["messages"][1]["content"]))
        return _char_reply(
            "We must guard the northern gate before dusk falls.",
            "Stay sharp.",
            None,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_rep)) as client:
        out_rep = await character_act(
            _act_input(), call=_caller(runtime_for(_rt_store(tmp_path / "r"), client))
        )
    assert len(rep_prompts) == 2
    assert REPETITION_CORRECTION in rep_prompts[1]
    assert out_rep == CharacterOutput(None, "Stay sharp.", None)


async def test_admissible_speech_intents_drops_and_resolve_mandates(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _setup_queue_state(run)
    state.characters[ActorId("C5")] = Character(
        Mind("Eva", "SECRET-PERS-C5", ["SECRET-KNOW-C5"], "steady"),
        Body("Eva", "tall", "coat"),
    )
    state.scene = Scene(
        "Tavern",
        "evening",
        [ActorId("C1"), ActorId("C2"), ActorId("C3"), ActorId("C4"), ActorId("C5"), "Player"],
        {"lighting": "dim"},
        {},
        {},
    )
    snap = _snap(state)
    state.history = InputHistory(
        0,
        [
            InputRecord(
                1,
                snap,
                None,
                [
                    HistoryRecord(
                        ActorId("C2"),
                        "We must guard the northern gate before dusk falls.",
                        "speech",
                        False,
                        None,
                        "zone",
                    ),
                    HistoryRecord(
                        ActorId("C1"),
                        "Code SENHA99 is active.",
                        "speech",
                        False,
                        [ActorId("C2")],
                        "whisper",
                    ),
                ],
            ),
            InputRecord(2, snap, None, []),
        ],
    )

    obs = ScopedEvent(
        SourceIndex(0),
        "observation",
        ActorId("C1"),
        "Rain taps the glass.",
        (ActorId("C1"), ActorId("C2"), ActorId("C3"), ActorId("C4"), ActorId("C5")),
        5,
    )
    dropped_agency = ScopedEvent(
        SourceIndex(1),
        "audible_speech",
        ActorId("C1"),
        "Eu assumo o comando agora.",
        (ActorId("C2"), ActorId("C3")),
        2,
    )
    dropped_echo = ScopedEvent(
        SourceIndex(2),
        "audible_speech",
        ActorId("C2"),
        "We must guard the northern gate before dusk falls.",
        (ActorId("C1"), ActorId("C3")),
        2,
    )
    dropped_id = ScopedEvent(
        SourceIndex(3),
        "audible_speech",
        ActorId("C2"),
        "Olhem para C2 perto da porta.",
        (ActorId("C1"), ActorId("C3")),
        2,
    )
    dropped_foreign = ScopedEvent(
        SourceIndex(4),
        "audible_speech",
        ActorId("C2"),
        "The guard and the captain will arrive at the gate.",
        (ActorId("C1"), ActorId("C3")),
        2,
    )
    dropped_leak = ScopedEvent(
        SourceIndex(5),
        "audible_speech",
        ActorId("C2"),
        "Usem SENHA99 imediatamente.",
        (ActorId("C1"), ActorId("C3")),
        2,
    )
    surv_c2_a = ScopedEvent(
        SourceIndex(6),
        "audible_speech",
        ActorId("C2"),
        "Tranquem o portão norte antes do anoitecer.",
        (ActorId("C1"), ActorId("C3"), ActorId("C4"), ActorId("C5")),
        4,
    )
    surv_c2_b = ScopedEvent(
        SourceIndex(7),
        "audible_speech",
        ActorId("C2"),
        "As lanternas da torre estão apagadas.",
        (ActorId("C1"), ActorId("C3")),
        2,
    )
    surv_c3 = ScopedEvent(
        SourceIndex(8),
        "audible_speech",
        ActorId("C3"),
        "Vou verificar as fechaduras da adega.",
        (ActorId("C1"), ActorId("C2"), ActorId("C4"), ActorId("C5")),
        4,
    )
    surv_c4 = ScopedEvent(
        SourceIndex(9),
        "audible_speech",
        ActorId("C4"),
        "Mantenham os cavalos prontos no pátio.",
        (ActorId("C1"), ActorId("C2")),
        2,
    )
    surv_c5 = ScopedEvent(
        SourceIndex(10),
        "audible_speech",
        ActorId("C5"),
        "Os vigias da ponte já retornaram.",
        (ActorId("C1"), ActorId("C3")),
        2,
    )
    events = (
        obs,
        dropped_agency,
        dropped_echo,
        dropped_id,
        dropped_foreign,
        dropped_leak,
        surv_c2_a,
        surv_c2_b,
        surv_c3,
        surv_c4,
        surv_c5,
    )

    drops: list[tuple[ActorId, SpeechDropReason, str]] = []

    def record_drop(
        session_id: SessionId,
        turn_number: int,
        subject: ActorId,
        reason: SpeechDropReason,
        detail: str,
    ) -> None:
        assert turn_number >= 1 and session_id
        drops.append((subject, reason, detail))

    pipe = SpeakersPipe.get(
        SpeakersInput(
            state,
            (ActorId("C2"),),
            events,
            2,
            None,
            TokenCount(256),
            language="Portuguese",
        )
    ).admit_intents(on_speech_drop=record_drop)

    assert [d[1] for d in drops] == [
        "agency",
        "echo",
        "internal_id",
        "foreign_language",
        "whisper_leak",
    ]
    assert pipe.container.pruned_events == (
        obs,
        surv_c2_a,
        surv_c2_b,
        surv_c3,
        surv_c4,
        surv_c5,
    )

    c2_user_prompt = ""

    def handle(req: httpx.Request) -> httpx.Response:
        nonlocal c2_user_prompt
        body = json.loads(req.content)
        sys_text = str(body["messages"][0]["content"])
        usr_text = str(body["messages"][1]["content"])
        if "You are Bruno." in sys_text:
            c2_user_prompt = usr_text
            return _char_reply(
                "O portão norte precisa ser trancado antes do anoitecer.",
                "Foco no portão.",
                "Bruno observa a porta.",
            )
        if "You are Caio." in sys_text:
            return _char_reply("Vou verificar as fechaduras da adega agora.", None, None)
        if "You are Dina." in sys_text:
            return _char_reply("Está tudo calmo por aqui.", None, None)
        return httpx.Response(400, json={"error": "bad request"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        call = _caller(runtime)
        await pipe.run_queue(call=call)
        await pipe.resolve_intents(call=call, on_speech_drop=record_drop)
        out = pipe.materialize()

    assert "THE ROOM MUST HEAR THIS FROM YOU THIS TURN:" in c2_user_prompt
    scene_ctx = c2_user_prompt.split("SCENE CONTEXT (what you perceive right now):\n", 1)[1]
    assert "Tranquem o portão norte" not in scene_ctx.split("THE ROOM MUST HEAR", 1)[0]
    assert "As lanternas da torre" not in scene_ctx.split("THE ROOM MUST HEAR", 1)[0]
    assert "Rain taps the glass." in scene_ctx

    resolve_drops = drops[5:]
    assert [(d[0], d[1]) for d in resolve_drops] == [
        (ActorId("C2"), "voiced_by_owner"),
        (ActorId("C2"), "mandate_ignored"),
        (ActorId("C4"), "routed_intent_missing"),
        (ActorId("C5"), "routing_failed"),
    ]

    # Canonical order of appended records: C2 queue (thought, speech, action),
    # C2 mandate_ignored (Narrator), C3 routed speech, C4 routed_intent_missing, C5 routing_failed.
    assert [(r.speaker, r.content_type, r.audience, r.audience_origin) for r in out.records] == [
        (ActorId("C2"), "thought", None, "zone"),
        (ActorId("C2"), "speech", None, "zone"),
        (ActorId("C2"), "action", None, "zone"),
        ("Narrator", "narration", [ActorId("C1"), ActorId("C3")], "zone"),
        (ActorId("C3"), "speech", None, "zone"),
        ("Narrator", "narration", [ActorId("C1"), ActorId("C2")], "zone"),
        ("Narrator", "narration", [ActorId("C1"), ActorId("C3")], "zone"),
    ]
    assert state.history.inputs[-1].records == out.records


async def test_character_act_wrapper_replaces_the_call_and_its_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`roles.character.act.run` is the former character.call/character.output seam."""
    run = Harness(tmp_path)
    state = _setup_queue_state(run)
    wire_calls = 0
    seen: list[ActInput] = []

    def handle(_req: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return _char_reply("Never", "Never", "Never")

    async def wrapped(
        initial: ActInput,
        *,
        call: ModelCall,
        on_whisper_guard: WhisperGuardSink | None = None,
    ) -> CharacterOutput:
        seen.append(initial)
        output = CharacterOutput("Wrapped speech.", "Wrapped thought.", "Wrapped intent.")
        return CharacterOutput(
            f"{output.speech} [filtered]",
            f"{output.thought} [filtered]",
            f"{output.action_intent} [filtered]",
        )

    monkeypatch.setattr(acting, "run", wrapped)
    events = (
        ScopedEvent(
            SourceIndex(0),
            "observation",
            ActorId("C1"),
            "Ana waits.",
            (ActorId("C1"), ActorId("C2")),
            2,
        ),
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        out = await running_speakers(
            SpeakersInput(state, (ActorId("C2"),), events, 2, None, TokenCount(256)),
            call=_caller(runtime_for(_rt_store(tmp_path), client)),
        )

    assert wire_calls == 0
    assert [(item.session_id, item.turn_number) for item in seen] == [(state.session_id, 2)]
    # The wrapper sees the character's own prompt input, never another sheet.
    assert "SECRET-KNOW-ANA" not in repr(seen[0].prompt)
    assert len(out.responses) == 1
    resp = out.responses[0]
    assert resp.speech == "Wrapped speech. [filtered]"
    assert resp.thought == "Wrapped thought. [filtered]"
    assert resp.action_intent == "Wrapped intent. [filtered]"
    assert [r.content for r in state.history.inputs[-1].records] == [
        "Wrapped thought. [filtered]",
        "Wrapped speech. [filtered]",
        "Wrapped intent. [filtered]",
    ]


async def test_suggest_actions_s25b_wire_guards_seams_and_retention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path)
    state = _setup_queue_state(run)
    snap = _snap(state)
    state.history = InputHistory(
        0,
        [
            InputRecord(
                1,
                snap,
                None,
                [
                    HistoryRecord(
                        ActorId("C1"),
                        "Code AMBER42 stays secret.",
                        "speech",
                        False,
                        [ActorId("C1")],
                        "whisper",
                    ),
                    HistoryRecord(
                        ActorId("C1"),
                        "We must hold the northern bridge until dawn.",
                        "speech",
                        False,
                        None,
                        "zone",
                    ),
                ],
            )
        ],
    )
    run.write(state)

    happy_items: list[JsonValue] = [
        {"speech": "Check the mooring lines.", "thought": "Stay alert.", "action_intent": None},
        {"speech": None, "thought": "Check the lock.", "action_intent": "Ana tests the latch."},
        {"speech": "Who goes there?", "thought": None, "action_intent": None},
    ]
    bodies: list[dict[str, JsonValue]] = []

    def handle_happy(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return _suggestions_reply(happy_items)

    core_moves = suggesting_moves.run

    async def moves(initial: MovesInput, *, call: ModelCall) -> list[SuggestedMove]:
        # The former suggestions.output seam: before retention, so a retry keeps it.
        assert initial.target_id == ActorId("C1")
        return [
            SuggestedMove(
                f"{item.speech} [hook]" if item.speech else "",
                f"{item.thought} [hook]" if item.thought else "",
                f"{item.action} [hook]" if item.action else "",
            )
            for item in await core_moves(initial, call=call)
        ]

    monkeypatch.setattr(suggesting_moves, "run", moves)
    _suffix_presentation(monkeypatch, " [filtered]")
    # Part 1: Happy path + moves seam + presentation seam + presentation.json retention.
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_happy)) as client:
        runtime = runtime_for(_rt_store(tmp_path / "h"), client)
        result = await suggesting_actions(
            SuggestActionsInput(SessionId(SID), TokenCount(1024)),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime),
            new_operation_id=lambda: "9" * 32,
        )

    assert len(bodies) == 1
    body = bodies[0]
    assert body["max_tokens"] == 3072
    rf = body["response_format"]
    assert isinstance(rf, dict) and isinstance(rf["json_schema"], dict)
    assert rf["json_schema"]["name"] == "character_move_suggestions"
    schema = rf["json_schema"]["schema"]
    assert isinstance(schema, dict) and isinstance(schema["properties"], dict)
    sug_prop = schema["properties"]["suggestions"]
    assert isinstance(sug_prop, dict)
    assert sug_prop["minItems"] == 3 and sug_prop["maxItems"] == 3

    msgs = body["messages"]
    assert isinstance(msgs, list) and isinstance(msgs[0], dict) and isinstance(msgs[1], dict)
    sys_msg = str(msgs[0]["content"])
    usr_msg = str(msgs[1]["content"])
    assert usr_msg.endswith(ALTERNATIVES_INSTRUCTION)
    combined = sys_msg + "\n" + usr_msg
    for forbidden in (
        "C1",
        "C2",
        "Player",
        "player",
        "human",
        "SECRET-PERS-BRUNO",
        "SECRET-KNOW-BRUNO",
    ):
        assert forbidden not in combined

    assert result.suggestions[0] == MoveSuggestion(
        "Check the mooring lines. [hook] [filtered]",
        "Stay alert. [hook] [filtered]",
        "",
    )
    assert result.suggestions[1] == MoveSuggestion(
        "",
        "Check the lock. [hook] [filtered]",
        "Ana tests the latch. [hook] [filtered]",
    )

    pres = run.store.read_json(f"sessions/{SID}/presentation.json")
    assert isinstance(pres, dict) and isinstance(pres["operations"], dict)
    entry = pres["operations"]["suggestions"]
    assert isinstance(entry, dict)
    assert entry["payload"] == {
        "suggestions": [
            {
                "speech": "Check the mooring lines. [hook]",
                "thought": "Stay alert. [hook]",
                "action": "",
            },
            {
                "speech": "",
                "thought": "Check the lock. [hook]",
                "action": "Ana tests the latch. [hook]",
            },
            {"speech": "Who goes there? [hook]", "thought": "", "action": ""},
        ]
    }

    # Part 2: Retry suggestion_output + deterministic fallbacks, core seams only.
    monkeypatch.undo()
    bad_items: list[JsonValue] = [
        {
            "speech": "I walk to the door. Wait here.",
            "thought": "Stay calm.",
            "action_intent": None,
        },
        {"speech": "Keep AMBER42 quiet.", "thought": "Careful.", "action_intent": None},
        {
            "speech": "We must hold the northern bridge until dawn.",
            "thought": "Keep watching.",
            "action_intent": None,
        },
    ]
    retry_prompts: list[str] = []

    def handle_retry(req: httpx.Request) -> httpx.Response:
        req_body = json.loads(req.content)
        retry_prompts.append(str(req_body["messages"][1]["content"]))
        return _suggestions_reply(bad_items)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_retry)) as client:
        runtime_r = runtime_for(_rt_store(tmp_path / "r"), client)
        retried = await suggesting_actions(
            SuggestActionsInput(SessionId(SID), TokenCount(1024)),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime_r),
            new_operation_id=lambda: "8" * 32,
        )

    assert len(retry_prompts) == 2
    assert "\nCORRECTION:\n" in retry_prompts[1]
    assert isinstance(runtime_r.sink, Sink)
    assert any(r.observation.guard_retry == "suggestion_output" for r in runtime_r.sink.records)
    assert retried.suggestions[0] == MoveSuggestion(
        "Wait here.", "Stay calm.", "I walk to the door."
    )
    assert retried.suggestions[1] == MoveSuggestion("Keep [indistinct] quiet.", "Careful.", "")
    assert retried.suggestions[2] == MoveSuggestion("", "Keep watching.", "")

    # Part 3: Missing session raises SessionNotFoundError with 0 wire calls.
    ghost_calls = 0

    def handle_ghost(_req: httpx.Request) -> httpx.Response:
        nonlocal ghost_calls
        ghost_calls += 1
        return _suggestions_reply(happy_items)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_ghost)) as client:
        runtime_g = runtime_for(_rt_store(tmp_path / "g"), client)
        with pytest.raises(SessionNotFoundError):
            await suggesting_actions(
                SuggestActionsInput(SessionId("ghost"), TokenCount(1024)),
                store=run.store,
                locks=run.locks,
                call=_caller(runtime_g),
                new_operation_id=lambda: "7" * 32,
            )

    assert ghost_calls == 0
