"""Real scope/history runs against reader_state23–142 and schema34 author oracles.

Only the full-project event boundary is finite: events and public codecs remain
outside this evidence. No original-runtime imports, private data or model calls.
"""

from copy import deepcopy
from typing import Literal

import pytest
from session_state_fakes import case

from backend_logic.sessions.reader.contracts import ReaderActor
from backend_logic.sessions.reader.project import run as projecting
from backend_logic.sessions.reader.project.contracts import EventProjection, Scope
from backend_logic.sessions.reader.project.contracts import Input as ReaderInput
from backend_logic.sessions.reader.project.history import run as history
from backend_logic.sessions.reader.project.history.contracts import Input as HistoryInput
from backend_logic.sessions.reader.project.history.pipeline import Pipe as HistoryPipe
from backend_logic.sessions.reader.project.pipeline import Pipe as ReaderPipe
from backend_logic.sessions.reader.project.scope import run as scoping
from backend_logic.sessions.reader.project.scope.pipeline import Pipe as ScopePipe
from backend_logic.sessions.state.contracts import ControlOwnership, SessionState
from backend_logic.sessions.state.history import HistoryRecord, InputHistory, InputRecord
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.identity.text import run as text_projection
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.characters.perspective import PersonView, Perspective
from backend_logic.world.fronts.contracts import NarrativeFront


def visibility_state() -> SessionState:
    state = case("reader-visibility", 7, "private mind and memory").state
    for actor, name in (("C2", "Bea"), ("C3", "Clara"), ("C4", "Dora"), ("C5", "Eva")):
        state.characters[ActorId(actor)] = Character(
            Mind(name, "private personality", ["private knowledge"], "private mood"),
            Body("not the mind name", "private description", "private outfit"),
        )
    state.scene.present_characters = [
        ActorId("C3"),
        ActorId("C1"),
        ActorId("C5"),
        ActorId("C2"),
        ActorId("C4"),
        "Player",
    ]
    state.character_perspectives = {}
    return state


def test_scope_absent_ledger_does_not_initialize_or_infer_identity() -> None:
    state = visibility_state()
    state.character_perspectives[ActorId("C2")] = Perspective(
        1, 1, {ActorId("C3"): PersonView("Clara", "their friend", 1)}, ["secret"], "secret", 1
    )
    unchanged = deepcopy(state)
    result = scoping.run(ReaderInput(state, ActorId("C1")))
    assert result.canonical_names == {
        ActorId("C1"): "Ada",
        ActorId("C2"): "Bea",
        ActorId("C3"): "Clara",
        ActorId("C4"): "Dora",
        ActorId("C5"): "Eva",
    }
    assert list(result.people) == [ActorId("C2"), ActorId("C3"), ActorId("C4"), ActorId("C5")]
    assert all(
        view == PersonView(None, "an unfamiliar person", 0) for view in result.people.values()
    )
    assert result.viewer == ReaderActor(ActorId("C1"), "Ada")
    assert result.labels[ActorId("C2")] == "an unfamiliar person"
    assert state == unchanged and ActorId("C1") not in state.character_perspectives


def test_scope_copies_only_current_other_identity_entries_and_detaches() -> None:
    state = visibility_state()
    a, b, retired = ActorId("C1"), ActorId("C2"), ActorId("retired")
    state.character_perspectives[a] = Perspective(
        3,
        8,
        {
            b: PersonView("Lyra", "the traveler", 4),
            a: PersonView("wrong self", "self", 2),
            retired: PersonView("Retired", "past person", 1),
        },
        ["private recent memory"],
        "private summary",
        7,
    )
    unchanged = deepcopy(state)
    result = scoping.run(ReaderInput(state, a))
    assert result.people[b] == PersonView("Lyra", "the traveler", 4)
    assert result.people[b] is not state.character_perspectives[a].people[b]
    assert result.labels[b] == "Lyra" and result.labels[a] == "Ada"
    assert a not in result.people and retired not in result.people
    assert result.people[ActorId("C3")] == PersonView(None, "an unfamiliar person", 0)
    for value in (result, result.people[b]):
        assert not hasattr(value, "recent_memory")
        assert not hasattr(value, "memory_summary")
        assert not hasattr(value, "initialized_turn")
        assert not hasattr(value, "personality")
        assert not hasattr(value, "knowledge")
    assert state == unchanged
    result.people[b].reference = "changed output"
    result.canonical_names[b] = "changed output"
    result.present.clear()
    assert state == unchanged


@pytest.mark.parametrize("viewer", ["missing", "Player", "Narrator"])
def test_scope_rejects_missing_and_reserved_viewer(viewer: str) -> None:
    state = visibility_state()
    actor = ActorId(viewer)
    if viewer != "missing":
        state.characters[actor] = deepcopy(state.characters[ActorId("C1")])
    unchanged = deepcopy(state)
    with pytest.raises(ValueError, match="registered nonreserved"):
        scoping.run(ReaderInput(state, actor))
    assert state == unchanged


@pytest.mark.parametrize("placement", ["placed", "unplaced", "no-zones"])
def test_scope_roster_is_direct_outgoing_not_front_reverse_transitive(
    placement: Literal["placed", "unplaced", "no-zones"],
) -> None:
    state = visibility_state()
    a, b, c, d, e = (ActorId(value) for value in ("C1", "C2", "C3", "C4", "C5"))
    state.scene.zones = {"room": ["hall"], "hall": ["garden"], "cellar": ["room"]}
    state.scene.positions = {a: "room", b: "hall", c: "garden", d: "cellar"}
    state.scene.present_characters.insert(0, ActorId("departed"))
    state.front_state.fronts = [
        NarrativeFront("front", "Shared", "private", [a, b, c, d, e], "active", [], [])
    ]
    if placement == "unplaced":
        del state.scene.positions[a]
    elif placement == "no-zones":
        state.scene.zones = {}
        state.scene.positions = {}
    unchanged = deepcopy(state)
    result = scoping.run(ReaderInput(state, a))
    expected = (
        [a, b] if placement == "placed" else ([] if placement == "unplaced" else [c, a, e, b, d])
    )
    assert result.present == expected
    assert result.viewer_zone == ("room" if placement == "placed" else None)
    assert state == unchanged


def test_history_keeps_historical_author_after_control_switch() -> None:
    state = visibility_state()
    a, b, c = ActorId("C1"), ActorId("C2"), ActorId("C3")
    state.history.inputs[0].records = [
        HistoryRecord(a, "old private thought", "thought", False, None, "whisper"),
        HistoryRecord(a, "old private whisper", "speech", True, [c], "whisper"),
        HistoryRecord(b, "my own thought", "thought", False, [], "whisper"),
    ]
    state.control = ControlOwnership(b)
    unchanged = deepcopy(state)
    second = history.run(HistoryInput(state.history, scoping.run(ReaderInput(state, b))))
    assert [record.content for record in second] == ["my own thought"]
    # Explicit caller viewer remains authoritative even though actual control is C2.
    first = history.run(HistoryInput(state.history, scoping.run(ReaderInput(state, a))))
    assert [record.content for record in first] == ["old private thought", "old private whisper"]
    assert first[1].speaker_routing_id == a and first[1].input_transformed
    assert first[1].audience == ["an unfamiliar person"]
    assert state == unchanged


def test_history_visibility_order_flags_narrator_and_audience_clipping() -> None:
    state = visibility_state()
    a, b, c, unknown = ActorId("C1"), ActorId("C2"), ActorId("C3"), ActorId("departed")
    state.scene.present_characters = [b, "Player"]  # Viewer may be absent, still eligible.
    state.character_perspectives[a] = Perspective(
        1, 1, {b: PersonView("Lyra", "traveler", 1)}, ["memory"], "summary", 1
    )
    anchor = deepcopy(state.history.inputs[0].before)
    anchor.scene.present_characters = [c, "Player"]  # Never a visibility authority.
    state.history = InputHistory(
        7,
        [
            InputRecord(8, deepcopy(anchor), None, []),
            InputRecord(
                9,
                deepcopy(anchor),
                None,
                [
                    HistoryRecord(b, "forged thought", "thought", True, [a], "whisper"),
                    HistoryRecord(b, "public thought", "thought", False, None, "zone"),
                    HistoryRecord(unknown, "unknown author", "speech", False, None, "zone"),
                    HistoryRecord(b, "Bea greets C1", "speech", True, None, "zone"),
                    HistoryRecord(b, "empty is not public", "speech", False, [], "whisper"),
                    HistoryRecord(b, "audible", "action", False, [c, a, b, a, unknown], "cluster"),
                    HistoryRecord(a, "own excluded whisper", "speech", True, [], "whisper"),
                ],
            ),
            InputRecord(
                10,
                deepcopy(anchor),
                None,
                [
                    HistoryRecord("Narrator", "A light appears", "narration", False, None, "zone"),
                    HistoryRecord(
                        "Narrator", "private narrator", "narration", False, [c], "whisper"
                    ),
                    HistoryRecord(
                        "Narrator", "forged narrator thought", "thought", False, [a], "whisper"
                    ),
                    HistoryRecord(a, "own thought excluded", "thought", False, [c], "whisper"),
                ],
            ),
        ],
    )
    unchanged = deepcopy(state)
    result = history.run(HistoryInput(state.history, scoping.run(ReaderInput(state, a))))
    assert [(row.turn_number, row.content, row.audience) for row in result] == [
        (9, "Lyra greets Ada", None),
        (9, "audible", ["Ada", "Lyra"]),
        (9, "own excluded whisper", []),
        (10, "A light appears", None),
        (10, "own thought excluded", []),
    ]
    assert [row.audience_origin for row in result] == [
        "zone",
        "cluster",
        "whisper",
        "zone",
        "whisper",
    ]
    assert [row.input_transformed for row in result] == [True, False, True, False, False]
    assert result[3].speaker == "Narrator" and result[3].speaker_routing_id is None
    assert result[0].speaker == "Lyra" and result[0].speaker_routing_id == b
    assert state == unchanged
    assert result[1].audience is not None
    result[1].audience.clear()
    result[0].content = "changed output"
    assert state == unchanged


@pytest.mark.parametrize("invalid", ["Player", "gap", "negative-floor"])
def test_selection_validates_history_before_selecting(invalid: str) -> None:
    state = visibility_state()
    a = ActorId("C1")
    # A valid post-scope fixture isolates selection from the independently owned text helper.
    scope = Scope({a: "Ada"}, {}, {a: "Ada"}, ReaderActor(a, "Ada"), None, [a])
    if invalid == "Player":
        state.history.inputs[0].records[0].speaker = ActorId("Player")
    elif invalid == "gap":
        state.history.inputs[0].turn_number = 2
    else:
        state.history.compacted_through = -1
    unchanged = deepcopy(state.history)
    pipe = HistoryPipe.get(HistoryInput(state.history, scope))
    with pytest.raises(ValueError):
        pipe.select_visible()
    assert pipe.container.visible is None and state.history == unchanged


def test_selection_requires_input_and_capture_requires_input() -> None:
    with pytest.raises(RuntimeError, match="history and scope"):
        HistoryPipe().select_visible()
    with pytest.raises(RuntimeError, match="state and viewer"):
        ScopePipe().capture_identities()


def test_history_recordless_suffix_and_compacted_floor_emit_no_rows() -> None:
    state = visibility_state()
    state.history.compacted_through = 12
    state.history.inputs[0].turn_number = 13
    state.history.inputs[0].records = []
    scope = scoping.run(ReaderInput(state, ActorId("C1")))
    assert history.run(HistoryInput(state.history, scope)) == []
    state.history.inputs.clear()
    assert state.history.current_turn_number == 12
    assert history.run(HistoryInput(state.history, scope)) == []


def test_hidden_text_never_enters_text_projection(monkeypatch: pytest.MonkeyPatch) -> None:
    state = visibility_state()
    a, b = ActorId("C1"), ActorId("C2")
    state.history.inputs[0].records = [
        HistoryRecord(b, "SECRET forged thought", "thought", False, [a], "whisper"),
        HistoryRecord(b, "SECRET whisper", "speech", False, [], "whisper"),
        HistoryRecord(b, "Bea greets C1", "speech", False, [a], "whisper"),
    ]
    scope = scoping.run(ReaderInput(state, a))
    original = text_projection.run
    seen: list[str] = []

    def guard(initial: TextInput) -> str:
        assert "SECRET" not in initial.text
        seen.append(initial.text)
        return original(initial)

    monkeypatch.setattr(text_projection, "run", guard)
    result = history.run(HistoryInput(state.history, scope))
    assert seen == ["Bea greets C1"]
    assert result[0].content == "an unfamiliar person greets Ada"


def test_full_project_uses_real_visibility_with_only_events_finite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = visibility_state()
    a, b = ActorId("C1"), ActorId("C2")
    state.control = ControlOwnership(b)
    state.scene.present_characters = [b, "Player"]
    state.history.inputs[0].records = [
        HistoryRecord(b, "SECRET forged thought", "thought", False, [a], "whisper"),
        HistoryRecord(b, "Bea greets C1", "speech", False, [a, b, ActorId("C3")], "whisper"),
    ]
    unchanged = deepcopy(state)

    def events(pipe: ReaderPipe) -> ReaderPipe:
        assert pipe.container.input == ReaderInput(state, a)
        assert pipe.container.scope is not None and pipe.container.scope.present == [b]
        assert pipe.container.history is not None and len(pipe.container.history) == 1
        pipe.container.occurrences = EventProjection([], [], {})
        return pipe

    monkeypatch.setattr(ReaderPipe, "project_events", events)
    result = projecting.run(ReaderInput(state, a))
    assert result.viewer == ReaderActor(a, "Ada")
    assert result.actors == [ReaderActor(b, "an unfamiliar person")]
    assert result.history[0].content == "an unfamiliar person greets Ada"
    assert result.history[0].audience == ["Ada", "an unfamiliar person"]
    assert result.scene.present_characters == ["an unfamiliar person"]
    assert result.can_undo and result.events == [] and result.pending_decisions == []
    assert state == unchanged
