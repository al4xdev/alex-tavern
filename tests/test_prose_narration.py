"""Blind prose renderer, clusters, repetition guard, and offstage strip tests (S28c 1..5)."""

import json
from copy import deepcopy
from pathlib import Path

import httpx
from test_compaction_restore import Harness
from test_director_beat import _make_state
from test_llm_exchange_connections import Bytes
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.roles.prose.render.contracts import REPETITION_CORRECTION, ModelCall
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as model
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import (
    HistoryRecord,
    InputHistory,
    InputRecord,
    UndoSnapshot,
)
from backend_logic.sessions.turn.narration.contracts import Input as NarrationInput
from backend_logic.sessions.turn.narration.run import run as rendering_turn_narration
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.perception.scope.contracts import ScopedEvent, SourceIndex
from backend_logic.world.scene.contracts import Scene

PRIOR_LINE = "The hearth fire crackles softly against the damp stone."
FRESH_RAIN = "Rain drums steadily on the slate roof."
FRESH_WIND = "Wind rattles the shutters outside."


def _caller(runtime: RuntimeState) -> ModelCall:
    binding = capture(runtime)

    async def sleep(_delay: float) -> None:
        return None

    async def call(request: ModelInput) -> CallOutput:
        return await model(request, binding=binding, sleep=sleep)

    return call


def _rt_store(tmp_path: Path) -> Store:
    root = tmp_path / "rt"
    root.mkdir(exist_ok=True)
    return Store(root)


def _snap(state: SessionState) -> UndoSnapshot:
    return UndoSnapshot(
        deepcopy(state.scene),
        0,
        {cid: deepcopy(c.body) for cid, c in state.characters.items()},
        {cid: c.mind.current_mood for cid, c in state.characters.items()},
        deepcopy(state.plugin_state),
        {},
        deepcopy(state.dispositions),
        0,
        None,
        deepcopy(state.durable_state),
        deepcopy(state.front_state),
        [],
        deepcopy(state.watcher),
    )


def _prose_reply(text: str) -> httpx.Response:
    payload: JsonValue = {"narration": text}
    body: JsonValue = {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
    }
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


async def test_basic_public_and_asymmetric_whisper_split(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    state.characters = {
        ActorId("C1"): Character(
            Mind("Ana", "SECRET-PERS-C1", ["SECRET-KNOW-C1"], "calm"),
            Body("Ana", "tall", "wool cloak"),
        ),
        ActorId("C2"): Character(
            Mind("Bruno", "SECRET-PERS-C2", ["SECRET-KNOW-C2"], "alert"),
            Body("Bruno", "stocky", "leather vest"),
        ),
        ActorId("C3"): Character(
            Mind("Caio", "SECRET-PERS-C3", ["SECRET-KNOW-C3"], "relaxed"),
            Body("Caio", "lean", "linen shirt"),
        ),
    }
    state.scene = Scene(
        "Tavern", "evening", [ActorId("C1"), ActorId("C2"), "Player"], {"lighting": "dim"}, {}, {}
    )
    snap = _snap(state)
    events = (
        ScopedEvent(
            SourceIndex(0),
            "observation",
            ActorId("C1"),
            "Steam rises from the kettle.",
            (ActorId("C1"), ActorId("C2")),
            2,
        ),
        ScopedEvent(
            SourceIndex(1),
            "audible_speech",
            ActorId("C2"),
            "SPEECH-EVENT-WORDS",
            (ActorId("C1"),),
            1,
        ),
    )
    blocking = {ActorId("C1"): "by hearth", ActorId("C2"): "near bar"}

    # Asymmetric C2->C2 whisper splits flat scene into [{"C1"}, {"C2"}] (S28c Case 1 discovery)
    state.history = InputHistory(
        0,
        [
            InputRecord(
                1,
                snap,
                None,
                [
                    HistoryRecord(ActorId("C1"), "SECRET-THOUGHT", "thought", False, None, "zone"),
                    HistoryRecord(
                        ActorId("C1"), "SECRET-SPEECH-WORDS", "speech", False, None, "zone"
                    ),
                    HistoryRecord(
                        ActorId("C2"), "SECRET-WHISPER", "speech", False, [ActorId("C2")], "whisper"
                    ),
                    HistoryRecord(
                        "Narrator",
                        "Earlier rain tapped the roof.",
                        "narration",
                        False,
                        None,
                        "zone",
                    ),
                    HistoryRecord(
                        ActorId("C1"), "Ana sets down a cup.", "action", False, None, "zone"
                    ),
                ],
            )
        ],
    )
    received: list[dict[str, JsonValue]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        received.append(json.loads(req.content))
        return _prose_reply(
            "Steam curls over the kettle \u2014 warm and steady \u2013 while Ana sets her cup down."
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        out_asym = await rendering_turn_narration(
            NarrationInput(
                state,
                events,
                (ActorId("C2"), ActorId("C1")),
                2,
                False,
                TokenCount(1024),
                blocking=blocking,
            ),
            call=_caller(runtime),
        )
        assert out_asym.clusters == (frozenset({ActorId("C1")}), frozenset({ActorId("C2")}))
        assert len(received) == 2
        assert [r.audience for r in out_asym.records] == [[ActorId("C1")], [ActorId("C2")]]
        assert [r.audience_origin for r in out_asym.records] == ["cluster", "cluster"]

        # Without asymmetric whisper: 1 cluster (None), 1 wire call, audience=None, origin="zone"
        received.clear()
        state.history.inputs[0].records.pop(2)
        out_pub = await rendering_turn_narration(
            NarrationInput(
                state,
                events,
                (ActorId("C2"), ActorId("C1")),
                2,
                False,
                TokenCount(1024),
                blocking=blocking,
            ),
            call=_caller(runtime),
        )

    assert out_pub.clusters == (None,)
    assert len(received) == 1
    assert out_pub.player_narration == (
        "Steam curls over the kettle, warm and steady-while Ana sets her cup down."
    )
    assert len(out_pub.records) == 1
    assert out_pub.records[0].audience is None and out_pub.records[0].audience_origin == "zone"
    msgs = received[0]["messages"]
    assert isinstance(msgs, list) and isinstance(msgs[1], dict)
    user = str(msgs[1]["content"])
    for forbidden in (
        "SECRET-THOUGHT",
        "SECRET-SPEECH-WORDS",
        "SECRET-WHISPER",
        "SPEECH-EVENT-WORDS",
        "SECRET-PERS-C1",
        "SECRET-KNOW-C1",
        "C1",
        "C2",
        "C3",
        "Player",
        "Caio",
    ):
        assert forbidden not in user
    assert "Ana [speech]: Ana fala" in user
    assert "(audible_speech)" not in user
    assert "(observation) Steam rises from the kettle." in user
    assert "BLOCKING (" in user and "Ana: by hearth" in user and "Bruno: near bar" in user


async def test_split_clusters_offstage_strip_and_privacy_refinement(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    state.characters = {
        ActorId("C1"): Character(Mind("Ana", "p1", [], "calm"), Body("Ana", "tall", "cloak")),
        ActorId("C2"): Character(Mind("Bruno", "p2", [], "alert"), Body("Bruno", "stocky", "vest")),
        ActorId("C3"): Character(Mind("Caio", "p3", [], "relaxed"), Body("Caio", "lean", "shirt")),
        ActorId("C4"): Character(
            Mind("Dina", "p4", [], "watchful"), Body("Dina", "lithe", "shawl")
        ),
    }
    state.scene = Scene(
        "Tavern",
        "evening",
        [ActorId("C1"), ActorId("C2"), ActorId("C3"), ActorId("C4"), "Player"],
        {"lighting": "dim"},
        {"hearth": [], "cellar": []},
        {
            ActorId("C1"): "hearth",
            ActorId("C2"): "hearth",
            ActorId("C3"): "cellar",
            ActorId("C4"): "cellar",
        },
    )
    state.history = InputHistory(
        0,
        [
            InputRecord(
                1,
                _snap(state),
                None,
                [
                    HistoryRecord(
                        "Narrator", "Rain taps the slate roof.", "narration", False, None, "zone"
                    )
                ],
            )
        ],
    )
    events = (
        ScopedEvent(
            SourceIndex(0),
            "observation",
            ActorId("C1"),
            "Ana stirs embers.",
            (ActorId("C2"),),
            1,
        ),
        ScopedEvent(
            SourceIndex(1),
            "observation",
            ActorId("C3"),
            "Caio inspects chest.",
            (ActorId("C4"),),
            1,
        ),
    )
    calls_2: list[str] = []

    def handle(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        user = str(body["messages"][1]["content"])
        calls_2.append(user)
        if "Caio inspects chest." in user:
            return _prose_reply("Caio unlocks the chest.")
        if "Ana stirs embers." in user:
            return _prose_reply("Ana pokes the embers. Caio unlocks the chest.")
        if "Bruno fala baixo" in user:
            return _prose_reply("Bruno shifts quietly beside the stone wall.")
        return _prose_reply("Ana watches the fire. Bruno shifts beside the hearth.")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        out2 = await rendering_turn_narration(
            NarrationInput(
                state,
                events,
                (ActorId("C2"), ActorId("C3"), ActorId("C1")),
                2,
                False,
                TokenCount(1024),
            ),
            call=_caller(runtime),
        )
        assert out2.clusters == (
            frozenset({ActorId("C1"), ActorId("C2")}),
            frozenset({ActorId("C3"), ActorId("C4")}),
        )
        assert out2.player_narration == "Ana pokes the embers."
        assert [(r.audience, r.audience_origin, r.content) for r in out2.records] == [
            ([ActorId("C1"), ActorId("C2")], "cluster", "Ana pokes the embers."),
            ([ActorId("C3"), ActorId("C4")], "cluster", "Caio unlocks the chest."),
        ]
        hearth_user = next(u for u in calls_2 if "hearth:" in u)
        cellar_user = next(u for u in calls_2 if "cellar:" in u)
        assert (
            "Caio" not in hearth_user and "Dina" not in hearth_user and "cellar" not in hearth_user
        )
        assert (
            "Ana" not in cellar_user and "Bruno" not in cellar_user and "hearth" not in cellar_user
        )

        # Case 3: privacy refinement within shared room preserves Bruno in staging_viewers
        del state.characters[ActorId("C3")]
        del state.characters[ActorId("C4")]
        state.scene = Scene(
            "Tavern",
            "evening",
            [ActorId("C1"), ActorId("C2"), "Player"],
            {"lighting": "dim"},
            {"hearth": []},
            {ActorId("C1"): "hearth", ActorId("C2"): "hearth"},
        )
        state.history = InputHistory(
            0,
            [
                InputRecord(
                    1,
                    _snap(state),
                    None,
                    [
                        HistoryRecord(
                            "Narrator", "Shadows lengthen.", "narration", False, None, "zone"
                        ),
                        HistoryRecord(
                            ActorId("C2"),
                            "PRIVATE-C2-ONLY",
                            "speech",
                            False,
                            [ActorId("C2")],
                            "whisper",
                        ),
                    ],
                )
            ],
        )
        calls_2.clear()
        out3 = await rendering_turn_narration(
            NarrationInput(
                state,
                (
                    ScopedEvent(
                        SourceIndex(0),
                        "observation",
                        ActorId("C1"),
                        "Ana tends the hearth fire.",
                        (ActorId("C2"),),
                        1,
                    ),
                ),
                (ActorId("C2"), ActorId("C1")),
                2,
                False,
                TokenCount(1024),
            ),
            call=_caller(runtime),
        )
    assert out3.clusters == (frozenset({ActorId("C1")}), frozenset({ActorId("C2")}))
    c1_user = next(u for u in calls_2 if "Bruno fala baixo" not in u)
    assert "Bruno:" in c1_user and "inside: Ana, Bruno" in c1_user
    assert out3.player_narration == "Ana watches the fire. Bruno shifts beside the hearth."


async def test_repetition_retry_strip_and_multi_beat_empty_skip(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    del state.characters[ActorId("C3")]
    state.scene = Scene(
        "Tavern", "evening", [ActorId("C1"), ActorId("C2"), "Player"], {"lighting": "dim"}, {}, {}
    )
    state.history = InputHistory(
        0,
        [
            InputRecord(
                1,
                _snap(state),
                None,
                [HistoryRecord("Narrator", PRIOR_LINE, "narration", False, None, "zone")],
            )
        ],
    )
    events = (
        ScopedEvent(
            SourceIndex(0),
            "observation",
            ActorId("C1"),
            "Ana listens to the storm outside.",
            (ActorId("C2"),),
            1,
        ),
    )
    mode = "retry_then_fresh"
    call_count = 0

    def handle(req: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        msgs = json.loads(req.content)["messages"]
        is_retry = msgs[-1]["content"] == REPETITION_CORRECTION
        if mode == "retry_then_fresh":
            return _prose_reply(FRESH_RAIN if is_retry else PRIOR_LINE)
        if mode == "both_echo_plus_fresh":
            return _prose_reply(f"{PRIOR_LINE} {FRESH_WIND}")
        return _prose_reply(PRIOR_LINE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        # 4a
        out4a = await rendering_turn_narration(
            NarrationInput(
                state, events, (ActorId("C2"), ActorId("C1")), 2, False, TokenCount(1024)
            ),
            call=_caller(runtime),
        )
        assert call_count == 2 and out4a.player_narration == FRESH_RAIN

        # 4b
        mode = "both_echo_plus_fresh"
        before = call_count
        out4b = await rendering_turn_narration(
            NarrationInput(
                state, events, (ActorId("C2"), ActorId("C1")), 2, False, TokenCount(1024)
            ),
            call=_caller(runtime),
        )
        assert call_count - before == 2 and out4b.player_narration == FRESH_WIND

        # 4c: echo only -> stripped to "" -> no records appended
        mode = "echo_only"
        before = call_count
        out4c = await rendering_turn_narration(
            NarrationInput(
                state, events, (ActorId("C2"), ActorId("C1")), 2, False, TokenCount(1024)
            ),
            call=_caller(runtime),
        )
        assert call_count - before == 2 and out4c.player_narration == "" and out4c.records == []

        # 5: multi_beat with empty events -> 0 LLM calls, gathers non-controlled perspectives
        prepared_for: list[ActorId] = []

        async def prep(viewer: ActorId, step: int, /) -> None:
            assert step == 2
            prepared_for.append(viewer)

        before = call_count
        out5 = await rendering_turn_narration(
            NarrationInput(state, (), (ActorId("C2"), ActorId("C1")), 2, True, TokenCount(1024)),
            call=_caller(runtime),
            prepare_perspective=prep,
        )
        assert call_count == before
        assert out5.player_narration == "" and out5.records == []
        assert prepared_for == [ActorId("C2")]
