"""Reader event projection with real identity text and explicitly selected evidence."""

from copy import deepcopy
from dataclasses import replace

import pytest

from backend_logic.sessions.reader.contracts import ObservedTag, ReaderActor, ReaderEvent
from backend_logic.sessions.reader.project.contracts import EventProjection, Scope
from backend_logic.sessions.reader.project.events import run as reading
from backend_logic.sessions.reader.project.events.contracts import Input
from backend_logic.sessions.reader.project.events.pipeline import Pipe
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text.pipeline import Pipe as TextPipe
from backend_logic.world.characters.perspective import PersonView
from backend_logic.world.fronts.contracts import FrontBeat, FrontEvent, FrontState, NarrativeFront
from backend_logic.world.fronts.events.validate.pipeline import Pipe as ValidationPipe
from backend_logic.world.physical.receipts import PhysicalReceipt


def scope() -> Scope:
    viewer, other, twin, remote = (ActorId(value) for value in ("C1", "C2", "C3", "C4"))
    return Scope(
        {viewer: "Ada", other: "Bea", twin: "Cyra", remote: "Dora"},
        {
            other: PersonView(None, "the visitor", 1),
            twin: PersonView(None, "the visitor", 1),
            remote: PersonView(None, "the distant person", 1),
        },
        {viewer: "Ada", other: "the visitor", twin: "the visitor", remote: "the distant person"},
        ReaderActor(viewer, "Ada"),
        "deck",
        [other, twin],
    )


def occurrence() -> FrontEvent:
    receipt = PhysicalReceipt(
        "transition",
        "door-id",
        "gate C2",
        "passage",
        "aperture",
        "closed",
        "open",
        "update-open",
        "transition-open",
        2,
    )
    return FrontEvent(
        "opened",
        "member",
        ["private"],
        "physical_outcome",
        [receipt],
        "C2 opens the gate beside Ada.",
        "Bea opens the gate",
        [ActorId("C1")],
        [],
        2,
    )


def fronts(events: list[FrontEvent]) -> FrontState:
    beat = FrontBeat(
        "beat",
        "SECRET objective",
        "SECRET exit",
        "active",
        [],
        0,
        3,
        [],
        [],
        "",
        [],
    )
    member = NarrativeFront(
        "member",
        "Bea's deck",
        "SECRET situation",
        [ActorId("C1")],
        "active",
        [],
        [beat],
    )
    private = NarrativeFront(
        "private",
        "SECRET private label",
        "SECRET situation",
        [ActorId("C2")],
        "active",
        [],
        [],
    )
    return FrontState(1, [member, private], events, [], None)


def selected(initial: Input, events: list[FrontEvent]) -> Pipe:
    # A valid mid-pipeline fixture: witness selection is a separate owned operation.
    pipe = Pipe.get(initial)
    pipe.container.witnessed = deepcopy(events)
    return pipe


def test_projects_all_allowed_text_with_real_identity_and_detaches_output() -> None:
    event = occurrence()
    event.witness_ids = [
        ActorId("C2"),
        ActorId("C4"),
        ActorId("C2"),
        ActorId("C1"),
        ActorId("C3"),
    ]
    initial = Input(fronts([event]), scope())
    before = deepcopy(initial)
    pipe = selected(initial, [event])
    witnessed_before = deepcopy(pipe.container.witnessed)
    result = pipe.project_observations().materialize()
    reference = "the visitor opens the gate"
    assert result == EventProjection(
        [
            ReaderEvent(
                "opened",
                reference,
                "the visitor's deck",
                "physical_outcome",
                "the visitor opens the gate beside Ada.",
                ["the visitor", "Ada", "the visitor"],
                2,
            )
        ],
        [ObservedTag("gate the visitor", "aperture", "open", "observation", reference)],
        {"opened": reference},
    )
    assert initial == before and pipe.container.witnessed == witnessed_before
    result.events[0].audience_names.append("presentation-only")
    result.tags.clear()
    result.visible_sources.clear()
    assert initial == before and pipe.container.witnessed == witnessed_before
    assert pipe.container.witnessed is not None
    pipe.container.witnessed[0].witness_ids.clear()
    assert result.events[0].audience_names == [
        "the visitor",
        "Ada",
        "the visitor",
        "presentation-only",
    ]


def test_latest_witnessed_receipt_uses_raw_key_dimension_and_keeps_insertion_order() -> None:
    first = occurrence()
    original = first.physical_changes[0]
    # Distinct raw keys collapse to the same projected label, but not the same tag.
    first.physical_changes.append(replace(original, entity_id="other-door", key="gate Bea"))
    first.physical_changes.append(
        replace(
            original,
            dimension="security",
            from_state="locked",
            to_state="unlocked",
        )
    )
    latest = replace(
        first,
        event_id="ajar",
        turn_number=4,
        public_reference="C2 leaves it ajar",
        physical_changes=[
            replace(
                original,
                from_state="open",
                to_state="ajar",
                turn_number=4,
                update_id="update-ajar",
                transition_id="transition-ajar",
            )
        ],
    )
    unseen = replace(
        latest,
        event_id="unseen-close",
        turn_number=5,
        witness_ids=[ActorId("C2")],
        public_reference="SECRET close",
        content="SECRET close",
        physical_changes=[
            replace(
                latest.physical_changes[0],
                from_state="ajar",
                to_state="closed",
                turn_number=5,
                update_id="update-close",
                transition_id="transition-close",
            )
        ],
    )
    initial = Input(fronts([unseen, latest, first]), scope())
    before = deepcopy(initial)
    result = selected(initial, [first, latest]).project_observations().materialize()
    assert result.tags == [
        ObservedTag(
            "gate the visitor", "aperture", "ajar", "observation", "the visitor leaves it ajar"
        ),
        ObservedTag(
            "gate the visitor", "aperture", "open", "observation", "the visitor opens the gate"
        ),
        ObservedTag(
            "gate the visitor", "security", "unlocked", "observation", "the visitor opens the gate"
        ),
    ]
    assert list(result.visible_sources) == ["opened", "ajar"]
    assert initial == before


@pytest.mark.parametrize("origin", [None, "absent", "private"])
def test_front_label_requires_participation_not_affected_membership(origin: str | None) -> None:
    event = replace(occurrence(), origin_front_id=origin, affected_front_ids=["member"])
    initial = Input(fronts([event]), scope())
    result = selected(initial, [event]).project_observations().materialize()
    assert result.events[0].source_front is None
    assert result.events[0].content == "the visitor opens the gate beside Ada."


def test_audience_uses_authorized_labels_without_reprojecting_alias() -> None:
    view = scope()
    view.people[ActorId("C2")] = PersonView("Cyra", "the visitor", 1)
    view.labels[ActorId("C2")] = "Cyra"
    event = replace(occurrence(), witness_ids=[ActorId("C2"), ActorId("C1")])
    result = selected(Input(fronts([event]), view), [event]).project_observations().materialize()
    # Prose mode would change this authorized label into C3's reference.
    assert result.events[0].audience_names == ["Cyra", "Ada"]


def finite_validation(monkeypatch: pytest.MonkeyPatch, trace: list[str]) -> None:
    """Replace only pending admission leaves; retain actual ordering and selection."""

    def shape(pipe: ValidationPipe) -> ValidationPipe:
        assert pipe.container.input is not None
        assert pipe.container.input.event.event_id in {"opened", "tie", "latest"}
        trace.append("shape:" + pipe.container.input.event.event_id)
        pipe.container.shape_checked = True
        return pipe

    def receipts(pipe: ValidationPipe) -> ValidationPipe:
        assert pipe.container.input is not None and pipe.container.shape_checked
        trace.append("receipts:" + pipe.container.input.event.event_id)
        pipe.container.receipts_checked = True
        return pipe

    monkeypatch.setattr(ValidationPipe, "validate_shape", shape)
    monkeypatch.setattr(ValidationPipe, "validate_receipts", receipts)


def test_real_run_selects_orders_deduplicates_before_any_text_projection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = occurrence()
    tie = replace(
        first,
        event_id="tie",
        origin_front_id="private",
        public_reference="C3 watches",
        content="Cyra watches.",
        physical_changes=[],
    )
    latest = replace(
        first,
        event_id="latest",
        turn_number=3,
        public_reference="C2 closes it",
        physical_changes=[
            replace(
                first.physical_changes[0],
                from_state="open",
                to_state="closed",
                turn_number=3,
                update_id="close-update",
                transition_id="close-transition",
            )
        ],
    )
    hidden = replace(
        first,
        event_id="hidden",
        witness_ids=[ActorId("C2")],
        turn_number=4,
        public_reference="SECRET hidden reference",
        content="SECRET hidden content",
    )
    duplicate = replace(first, public_reference="SECRET duplicate", content="SECRET duplicate")
    initial = Input(fronts([latest, first, tie, hidden, duplicate]), scope())
    before = deepcopy(initial)
    trace: list[str] = []
    finite_validation(monkeypatch, trace)
    original = TextPipe.prepare_view

    def prepare(pipe: TextPipe) -> TextPipe:
        assert pipe.container.input is not None
        text_input = pipe.container.input
        assert "SECRET" not in text_input.text
        assert text_input.mode == "prose"
        assert text_input.canonical_names == initial.scope.canonical_names
        assert text_input.people == initial.scope.people
        assert text_input.viewer_id == initial.scope.viewer.routing_id
        trace.append("text:" + text_input.text)
        return original(pipe)

    monkeypatch.setattr(TextPipe, "prepare_view", prepare)
    result = reading.run(initial)
    assert [event.occurrence_key for event in result.events] == ["opened", "tie", "latest"]
    assert trace[:6] == [
        "shape:opened",
        "receipts:opened",
        "shape:tie",
        "receipts:tie",
        "shape:latest",
        "receipts:latest",
    ]
    assert all(entry.startswith("text:") for entry in trace[6:])
    assert result.events[1].source_front is None
    assert result.tags == [
        ObservedTag(
            "gate the visitor",
            "aperture",
            "closed",
            "observation",
            "the visitor closes it",
        )
    ]
    assert initial == before


def test_empty_selected_result_is_legitimate_and_has_no_text_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(pipe: TextPipe) -> TextPipe:
        pytest.fail("No authorized occurrence means no text to project")

    monkeypatch.setattr(TextPipe, "prepare_view", forbidden)
    hidden = replace(occurrence(), witness_ids=[ActorId("C2")])
    initial = Input(fronts([hidden]), scope())
    assert reading.run(initial) == EventProjection([], [], {})


@pytest.mark.parametrize("missing_input", [False, True])
def test_requires_both_input_and_witnessed_precondition(missing_input: bool) -> None:
    pipe = Pipe() if missing_input else Pipe.get(Input(fronts([]), scope()))
    if missing_input:
        pipe.container.witnessed = []
    with pytest.raises(RuntimeError, match="requires witnessed"):
        pipe.project_observations()
    assert pipe.container.output is None


def test_real_identity_failure_propagates_without_partial_output_or_input_mutation() -> None:
    event = occurrence()
    view = scope()
    del view.people[ActorId("C4")]
    initial = Input(fronts([event]), view)
    before = deepcopy(initial)
    pipe = selected(initial, [event])
    with pytest.raises(ValueError, match="PersonView"):
        pipe.project_observations()
    assert pipe.container.output is None and initial == before


def test_late_text_failure_does_not_publish_partial_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = occurrence()
    initial = Input(fronts([event]), scope())
    before = deepcopy(initial)
    pipe = selected(initial, [event])
    original = TextPipe.prepare_view

    def prepare(text_pipe: TextPipe) -> TextPipe:
        assert text_pipe.container.input is not None
        if text_pipe.container.input.text == event.physical_changes[0].key:
            raise ValueError("receipt-key projection refused")
        return original(text_pipe)

    monkeypatch.setattr(TextPipe, "prepare_view", prepare)
    with pytest.raises(ValueError, match="receipt-key projection refused"):
        pipe.project_observations()
    assert pipe.container.output is None and initial == before
