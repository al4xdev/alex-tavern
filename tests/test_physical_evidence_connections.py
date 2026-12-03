"""Real validation/observation runs with finite leaves, not full canonical admission."""

from copy import deepcopy
from dataclasses import dataclass, replace

import pytest
from reader_projection_fakes import projection_case

from backend_logic.sessions.reader.contracts import ObservedTag, ReaderEvent
from backend_logic.sessions.reader.project import run as projecting
from backend_logic.sessions.reader.project.contracts import EventProjection, Scope
from backend_logic.sessions.reader.project.contracts import Input as ProjectionInput
from backend_logic.sessions.reader.project.events import run as reader_events
from backend_logic.sessions.reader.project.events.contracts import Input as ReaderInput
from backend_logic.sessions.reader.project.events.pipeline import Pipe as ReaderPipe
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import FrontBeat, FrontEvent, FrontState, NarrativeFront
from backend_logic.world.fronts.events.validate.pipeline import Pipe as ValidationPipe
from backend_logic.world.fronts.events.witnessed import run as witnessed
from backend_logic.world.fronts.events.witnessed.contracts import Input as WitnessInput
from backend_logic.world.fronts.physical.validate import run as physical
from backend_logic.world.fronts.physical.validate.contracts import Input as PhysicalInput
from backend_logic.world.fronts.physical.validate.occurrence.contracts import Input as BindingInput
from backend_logic.world.fronts.physical.validate.occurrence.pipeline import Pipe as BindingPipe
from backend_logic.world.fronts.physical.validate.pipeline import Pipe as PhysicalPipe
from backend_logic.world.physical.contracts import DurableState, PassageEntity, PhysicalValue
from backend_logic.world.physical.receipts import PhysicalCondition, PhysicalReceipt


@dataclass
class Case:
    fronts: FrontState
    world: DurableState
    scope: Scope
    expected: EventProjection


@pytest.mark.parametrize("finite_leaves", [True, False])
def test_actual_reader_parent_connects_event_child(
    monkeypatch: pytest.MonkeyPatch,
    finite_leaves: bool,
) -> None:
    sample = projection_case("parent-evidence", 3, "own-private")
    before = deepcopy(sample.canonical.state)
    trace: list[str] = []
    if finite_leaves:
        finite_validation(monkeypatch, sample.canonical.state.front_state.events, trace)

        def project(pipe: ReaderPipe) -> ReaderPipe:
            assert pipe.container.input == ReaderInput(
                sample.canonical.state.front_state, sample.scope
            )
            assert pipe.container.witnessed == sample.canonical.state.front_state.events
            pipe.container.output = deepcopy(sample.occurrences)
            trace.append("project")
            return pipe

        monkeypatch.setattr(ReaderPipe, "project_observations", project)
    result = projecting.run(ProjectionInput(sample.canonical.state, ActorId("C1")))
    assert result.events == sample.occurrences.events
    assert result.history == sample.history and result.scene == sample.scene
    assert result.pending_decisions == sample.decisions
    assert sample.canonical.state == before
    if finite_leaves:
        assert trace == ["shape:event0", "receipts:event0", "project"]


def evidence_case() -> Case:
    a, b = ActorId("C1"), ActorId("C2")
    scope = projection_case("evidence", 3, "own-private").scope
    opened = PhysicalReceipt(
        "transition",
        "door-id",
        "hatch C2",
        "passage",
        "aperture",
        "closed",
        "open",
        "update-open",
        "transition-open",
        2,
    )
    closed = replace(
        opened,
        from_state="open",
        to_state="closed",
        update_id="update-close",
        transition_id="transition-close",
        turn_number=3,
    )
    old = FrontEvent(
        "opened",
        "front",
        ["front"],
        "physical_outcome",
        [opened],
        "C2 opens it.",
        "C2 opens the hatch",
        [a],
        [],
        2,
    )
    new = FrontEvent(
        "closed",
        "front",
        ["front"],
        "physical_outcome",
        [closed],
        "SECRET unseen closure",
        "SECRET source",
        [b],
        [],
        3,
    )
    goal = PhysicalCondition("hatch C2", "aperture", "open", "attained")
    beat = FrontBeat(
        "beat",
        "Open hatch",
        "Opened",
        "completed",
        ["opened"],
        1,
        4,
        [goal],
        [goal],
        "",
        [],
    )
    front = NarrativeFront("front", "Bea's deck", "SECRET planning", [a], "active", [], [beat])
    world = DurableState(
        {
            "door-id": PassageEntity(
                "door-id",
                "hatch C2",
                "deck",
                0,
                "bootstrap",
                {"aperture": PhysicalValue("closed", 3, "update-close", "transition-close")},
            )
        }
    )
    reference = "an unfamiliar person opens the hatch"
    expected = EventProjection(
        [
            ReaderEvent(
                "opened",
                reference,
                "an unfamiliar person's deck",
                "physical_outcome",
                "an unfamiliar person opens it.",
                ["Ada"],
                2,
            )
        ],
        [ObservedTag("hatch an unfamiliar person", "aperture", "open", "observation", reference)],
        {"opened": reference},
    )
    return Case(FrontState(2, [front], [new, old], [], None), world, scope, expected)


def finite_validation(
    monkeypatch: pytest.MonkeyPatch,
    events: list[FrontEvent],
    trace: list[str],
    *,
    refuse: str | None = None,
) -> None:
    def shape(pipe: ValidationPipe) -> ValidationPipe:
        assert pipe.container.input is not None
        assert pipe.container.input.event in events
        assert not pipe.container.shape_checked and not pipe.container.receipts_checked
        trace.append("shape:" + pipe.container.input.event.event_id)
        pipe.container.shape_checked = True
        return pipe

    def receipts(pipe: ValidationPipe) -> ValidationPipe:
        assert pipe.container.input is not None and pipe.container.shape_checked
        trace.append("receipts:" + pipe.container.input.event.event_id)
        if pipe.container.input.event.event_id == refuse:
            raise ValueError("synthetic receipt refusal")
        pipe.container.receipts_checked = True
        return pipe

    monkeypatch.setattr(ValidationPipe, "validate_shape", shape)
    monkeypatch.setattr(ValidationPipe, "validate_receipts", receipts)


@pytest.mark.parametrize("finite_leaves", [True, False])
def test_same_evidence_can_prove_past_opening_without_revealing_unseen_closure(
    monkeypatch: pytest.MonkeyPatch,
    finite_leaves: bool,
) -> None:
    sample = evidence_case()
    unchanged = deepcopy(sample)
    trace: list[str] = []
    if finite_leaves:
        finite_validation(monkeypatch, sample.fronts.events, trace)

        def bindings(pipe: BindingPipe) -> BindingPipe:
            assert pipe.container.input is not None
            assert pipe.container.input.event in sample.fronts.events
            assert pipe.container.input == BindingInput(pipe.container.input.event, sample.world)
            assert pipe.container.occurrence_checked
            entity = pipe.container.input.world.physical_entities["door-id"]
            assert isinstance(entity, PassageEntity)
            assert entity.dimensions["aperture"].state == "closed"
            assert sample.fronts.events[1].physical_changes[0].to_state == "open"
            trace.append("bindings:" + pipe.container.input.event.event_id)
            pipe.container.bindings_checked = True
            return pipe

        def conditions(pipe: PhysicalPipe) -> PhysicalPipe:
            assert pipe.container.input is not None and pipe.container.occurrences_checked
            beat = pipe.container.input.fronts.fronts[0].beats[0]
            assert beat.attained_conditions == [
                PhysicalCondition("hatch C2", "aperture", "open", "attained")
            ]
            assert beat.evidence_event_ids == ["opened"]
            trace.append("conditions")
            pipe.container.conditions_checked = True
            return pipe

        def projection(pipe: ReaderPipe) -> ReaderPipe:
            assert pipe.container.input == ReaderInput(sample.fronts, sample.scope)
            assert pipe.container.witnessed == [sample.fronts.events[1]]
            assert pipe.container.witnessed[0] is not sample.fronts.events[1]
            trace.append("project")
            pipe.container.output = deepcopy(sample.expected)
            return pipe

        monkeypatch.setattr(BindingPipe, "confirm_bindings", bindings)
        monkeypatch.setattr(PhysicalPipe, "confirm_conditions", conditions)
        monkeypatch.setattr(ReaderPipe, "project_observations", projection)

    physical.run(PhysicalInput(sample.fronts, sample.world))
    result = reader_events.run(ReaderInput(sample.fronts, sample.scope))
    assert result == sample.expected and sample == unchanged
    if finite_leaves:
        assert trace == [
            "shape:closed",
            "receipts:closed",
            "bindings:closed",
            "shape:opened",
            "receipts:opened",
            "bindings:opened",
            "conditions",
            "shape:opened",
            "receipts:opened",
            "project",
        ]
    result.events[0].audience_names.clear()
    result.visible_sources.clear()
    assert sample == unchanged


def test_witness_selection_precedes_validation_and_duplicate_admission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = evidence_case()
    old = sample.fronts.events[1]
    # Deliberately malformed LOCAL input: not a canonically admitted FrontState.
    hidden = replace(
        sample.fronts.events[0],
        physical_changes=[
            replace(old.physical_changes[0], change_kind="registration", transition_id="illegal")
        ],
    )
    duplicate = replace(old, content="SECRET duplicate", public_reference="")
    events = [hidden, old, duplicate]
    trace: list[str] = []
    finite_validation(monkeypatch, [old], trace)
    result = witnessed.run(WitnessInput(events, ActorId("C1")))
    assert result == [old] and trace == ["shape:opened", "receipts:opened"]
    result[0].physical_changes.clear()
    assert old.physical_changes and hidden.physical_changes


@pytest.mark.parametrize("missing_reference", [False, True])
def test_observation_failure_does_not_reach_projection(
    monkeypatch: pytest.MonkeyPatch,
    missing_reference: bool,
) -> None:
    sample = evidence_case()
    old = sample.fronts.events[1]
    if missing_reference:
        old.public_reference = " "
    trace: list[str] = []
    finite_validation(
        monkeypatch,
        [old],
        trace,
        refuse=None if missing_reference else old.event_id,
    )

    def forbidden(pipe: ReaderPipe) -> ReaderPipe:
        pytest.fail("Projection cannot see a failed observation")

    monkeypatch.setattr(ReaderPipe, "project_observations", forbidden)
    before = deepcopy(sample)
    with pytest.raises(ValueError, match="references|synthetic receipt"):
        reader_events.run(ReaderInput(sample.fronts, sample.scope))
    assert sample == before and trace == ["shape:opened", "receipts:opened"]


def test_intrinsic_failure_prevents_canonical_binding_and_conditions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = evidence_case()
    trace: list[str] = []
    finite_validation(monkeypatch, sample.fronts.events, trace, refuse="closed")

    def forbidden(pipe: BindingPipe) -> BindingPipe:
        pytest.fail("World binding must not precede intrinsic evidence validation")

    monkeypatch.setattr(BindingPipe, "confirm_bindings", forbidden)
    before = deepcopy(sample)
    with pytest.raises(ValueError, match="synthetic receipt refusal"):
        physical.run(PhysicalInput(sample.fronts, sample.world))
    assert sample == before and trace == ["shape:closed", "receipts:closed"]


def test_first_binding_failure_precedes_later_occurrence_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = evidence_case()
    trace: list[str] = []
    finite_validation(monkeypatch, [sample.fronts.events[0]], trace)

    def refuse(pipe: BindingPipe) -> BindingPipe:
        assert pipe.container.input is not None and pipe.container.occurrence_checked
        assert pipe.container.input.event.event_id == "closed"
        trace.append("bindings:closed")
        raise ValueError("synthetic canonical binding refusal")

    monkeypatch.setattr(BindingPipe, "confirm_bindings", refuse)
    before = deepcopy(sample)
    with pytest.raises(ValueError, match="synthetic canonical binding refusal"):
        physical.run(PhysicalInput(sample.fronts, sample.world))
    assert sample == before
    assert trace == ["shape:closed", "receipts:closed", "bindings:closed"]
