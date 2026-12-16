"""Rehearse actual identity/reader compositions before scoped leaf implementation."""

from copy import deepcopy
from typing import Literal

import pytest
from reader_projection_fakes import projection_case

from backend_logic.sessions.reader.contracts import ReaderDecision, ReaderEvent, ReaderScene
from backend_logic.sessions.reader.project import run as projecting
from backend_logic.sessions.reader.project.contracts import EventProjection
from backend_logic.sessions.reader.project.contracts import Input as ReaderInput
from backend_logic.sessions.reader.project.history.contracts import Input as HistoryInput
from backend_logic.sessions.reader.project.history.contracts import VisibleRecord
from backend_logic.sessions.reader.project.history.pipeline import Pipe as HistoryPipe
from backend_logic.sessions.reader.project.pipeline import Pipe as ReaderPipe
from backend_logic.sessions.reader.project.scope.contracts import Identities
from backend_logic.sessions.reader.project.scope.pipeline import Pipe as ScopePipe
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text import run as text_projection
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.characters.identity.text.pipeline import Pipe as TextPipe
from backend_logic.world.characters.perspective import PersonView
from backend_logic.world.fronts.contracts import PendingDecision


@pytest.mark.parametrize(
    "mode,known,prepared_name,prepared_reference,after_people,expected",
    [
        ("prose", "Lyra", None, "Lyra", "Lyra meets Lyra near C1", "Lyra meets Lyra near Ada"),
        ("label", "Lyra", "Lyra", "traveler", "Bea meets Lyra near C1", "Bea meets Lyra near Ada"),
        (
            "prose",
            None,
            None,
            "traveler",
            "traveler meets traveler near C1",
            "traveler meets traveler near Ada",
        ),
        (
            "label",
            None,
            "traveler",
            "traveler",
            "Bea meets traveler near C1",
            "Bea meets traveler near Ada",
        ),
    ],
)
def test_text_run_handoffs_with_exact_finite_leaves(
    monkeypatch: pytest.MonkeyPatch,
    mode: Literal["prose", "label"],
    known: str | None,
    prepared_name: str | None,
    prepared_reference: str,
    after_people: str,
    expected: str,
) -> None:
    a, b = ActorId("C1"), ActorId("C2")
    initial = TextInput(
        "Bea meets C2 near C1", {a: "Ada", b: "Bea"}, {b: PersonView(known, "traveler", 4)}, a, mode
    )
    unchanged = deepcopy(initial)
    people = {b: PersonView(prepared_name, prepared_reference, 4)}
    trace: list[str] = []

    def prepare(pipe: TextPipe) -> TextPipe:
        assert pipe.container.input == initial
        pipe.container.people, pipe.container.projected = deepcopy(people), initial.text
        trace.append("prepare")
        return pipe

    def replace_people(pipe: TextPipe) -> TextPipe:
        assert pipe.container.people == people and pipe.container.projected == initial.text
        pipe.container.projected = after_people
        trace.append("people")
        return pipe

    def remaining(pipe: TextPipe) -> TextPipe:
        assert pipe.container.projected == after_people
        pipe.container.projected = expected
        trace.append("remaining")
        return pipe

    def confirm(pipe: TextPipe) -> TextPipe:
        assert pipe.container.projected == expected
        pipe.container.confirmed = True
        trace.append("confirm")
        return pipe

    monkeypatch.setattr(TextPipe, "prepare_view", prepare)
    monkeypatch.setattr(TextPipe, "replace_people", replace_people)
    monkeypatch.setattr(TextPipe, "replace_uncovered_ids", remaining)
    monkeypatch.setattr(TextPipe, "confirm_projection", confirm)
    assert text_projection.run(initial) == expected
    assert initial == unchanged and trace == ["prepare", "people", "remaining", "confirm"]


@pytest.mark.parametrize("finite_leaves", [True, False])
def test_real_reader_children_and_text_runs_before_materialization(
    monkeypatch: pytest.MonkeyPatch,
    finite_leaves: bool,
) -> None:
    fixture = projection_case("identity-handoff", 7, "Bea near C1")
    state = fixture.canonical.state
    unchanged = deepcopy(state)
    a, b = ActorId("C1"), ActorId("C2")
    trace: list[str] = []
    calls: list[TextInput] = []
    allowed: dict[tuple[str, Literal["prose", "label", "unledgered"]], tuple[str, str]] = {
        ("Ada", "label"): ("Ada", "Ada"),
        ("an unfamiliar person", "label"): ("an unfamiliar person", "an unfamiliar person"),
        ("Bea near C1", "prose"): ("an unfamiliar person near C1", "an unfamiliar person near Ada"),
        ("Harbor", "prose"): ("Harbor", "Harbor"),
        ("night", "prose"): ("night", "night"),
        ("Respond?", "prose"): ("Respond?", "Respond?"),
    }

    def capture(pipe: ScopePipe) -> ScopePipe:
        assert pipe.container.input == ReaderInput(state, a)
        pipe.container.identities = Identities(
            deepcopy(fixture.scope.canonical_names),
            deepcopy(fixture.scope.people),
            a,
            None,
            [a, b],
        )
        trace.append("capture")
        return pipe

    def select(pipe: HistoryPipe) -> HistoryPipe:
        assert pipe.container.input == HistoryInput(state.history, fixture.scope)
        assert state.history.inputs[1].records[0].content == "other-private"
        pipe.container.visible = [VisibleRecord(1, deepcopy(state.history.inputs[0].records[0]))]
        trace.append("select")
        return pipe

    def prepare(pipe: TextPipe) -> TextPipe:
        initial = pipe.container.input
        assert initial is not None
        assert (initial.text, initial.mode) in allowed  # Other actor's thought must never arrive.
        assert initial == TextInput(
            initial.text, fixture.scope.canonical_names, fixture.scope.people, a, initial.mode
        )
        pipe.container.people = {
            b: PersonView(
                "an unfamiliar person" if initial.mode == "label" else None,
                "an unfamiliar person",
                0,
            )
        }
        pipe.container.projected = initial.text
        calls.append(deepcopy(initial))
        return pipe

    def people(pipe: TextPipe) -> TextPipe:
        initial = pipe.container.input
        assert initial is not None and pipe.container.projected == initial.text
        assert pipe.container.people is not None
        pipe.container.projected = allowed[(initial.text, initial.mode)][0]
        return pipe

    def remaining(pipe: TextPipe) -> TextPipe:
        initial = pipe.container.input
        assert initial is not None
        assert pipe.container.projected == allowed[(initial.text, initial.mode)][0]
        pipe.container.projected = allowed[(initial.text, initial.mode)][1]
        return pipe

    def confirm(pipe: TextPipe) -> TextPipe:
        initial = pipe.container.input
        assert initial is not None
        assert pipe.container.projected == allowed[(initial.text, initial.mode)][1]
        pipe.container.confirmed = True
        return pipe

    def events(pipe: ReaderPipe) -> ReaderPipe:
        assert pipe.container.scope == fixture.scope
        assert pipe.container.history is not None
        assert pipe.container.history[0].content == "an unfamiliar person near Ada"
        pipe.container.occurrences = deepcopy(fixture.occurrences)
        trace.append("events")
        return pipe

    if finite_leaves:
        monkeypatch.setattr(ScopePipe, "capture_identities", capture)
        monkeypatch.setattr(HistoryPipe, "select_visible", select)
        monkeypatch.setattr(TextPipe, "prepare_view", prepare)
        monkeypatch.setattr(TextPipe, "replace_people", people)
        monkeypatch.setattr(TextPipe, "replace_uncovered_ids", remaining)
        monkeypatch.setattr(TextPipe, "confirm_projection", confirm)
    monkeypatch.setattr(ReaderPipe, "project_events", events)  # Still an unresolved boundary.
    result = projecting.run(ReaderInput(state, a))
    assert result.history[0].content == "an unfamiliar person near Ada"
    assert len(result.history) == 1 and result.history[0].speaker == "Ada"
    assert result.scene == fixture.scene and result.pending_decisions == fixture.decisions
    assert result.events == fixture.occurrences.events
    assert result.can_undo and result.revision == 7 and state == unchanged
    assert trace == (["capture", "select", "events"] if finite_leaves else ["events"])
    if finite_leaves:
        assert [call.mode for call in calls] == [
            "label",
            "label",
            "prose",
            "prose",
            "prose",
            "prose",
        ]


@pytest.mark.parametrize(
    "name,text,expected",
    [
        ("Dr.", "Dr. arrived.", "traveler arrived."),
        ("(Fox)", "Meet (Fox) now.", "Meet traveler now."),
        ("Dr.", "aDr. and Dr.x are codes", "aDr. and Dr.x are codes"),
    ],
)
def test_unknown_canonical_names_with_punctuation_do_not_escape_projection(
    name: str,
    text: str,
    expected: str,
) -> None:
    a, b = ActorId("C1"), ActorId("C2")
    assert (
        text_projection.run(
            TextInput(
                text,
                {a: "Ada", b: name},
                {b: PersonView(None, "traveler", 0)},
                a,
                "prose",
            )
        )
        == expected
    )


def test_scene_and_decision_compositions_use_only_scoped_fields() -> None:
    # Valid mid-pipeline scope/events; the unresolved event policy is NOT executed.
    fixture = projection_case("sections", 8, "private")
    state, scope = fixture.canonical.state, fixture.scope
    a, b = ActorId("C1"), ActorId("C2")
    state.scene.location = "Bea's dock"
    state.scene.time_of_day = "after C1 spoke"
    state.scene.positions = {a: "room C1", b: "remote SECRET"}
    state.scene.zones = {"room C1": ["room C2"], "room C2": ["hidden SECRET"]}
    state.scene.physical_facts = {"SECRET": "not observed"}
    scope.viewer_zone, scope.present = "room C1", [a]
    seen = state.front_state.events[0]
    seen.event_id, seen.public_reference = "seen", "Already projected observation"
    hidden = deepcopy(seen)
    hidden.event_id, hidden.witness_ids = "hidden", [b]
    hidden.content = hidden.public_reference = "SECRET"
    state.front_state.events.append(hidden)
    state.front_state.decisions = [
        PendingDecision(
            "decision-public", None, a, "Ask C2?", ["seen", "hidden"], "pending", None, "SECRET"
        ),
        PendingDecision("other-private", None, b, "SECRET", [], "pending", None, "SECRET"),
        PendingDecision("answered-private", None, a, "SECRET", [], "answered", "seen", "SECRET"),
    ]
    unchanged = deepcopy(state)
    pipe = ReaderPipe.get(ReaderInput(state, a))
    pipe.container.scope = scope
    pipe.container.occurrences = EventProjection(
        [ReaderEvent("seen", seen.public_reference, None, "observation", "A knock.", ["Ada"], 2)],
        [],
        {"seen": "Already projected observation"},
    )
    pipe.project_scene().project_decisions()
    assert pipe.container.scene == ReaderScene(
        "an unfamiliar person's dock",
        "after Ada spoke",
        ["Ada"],
        {"Ada": "room Ada"},
        {"room Ada": ["room an unfamiliar person"]},
    )
    assert pipe.container.decisions == [
        ReaderDecision(
            "decision-public",
            "Ask an unfamiliar person?",
            ["Already projected observation"],
        )
    ]
    assert state == unchanged
