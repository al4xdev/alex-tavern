"""Actual S6 probe prefix and child runs; physical/body leaves faked.

These are handoff rehearsals, not physical selection parity tests.
"""

from copy import deepcopy
from typing import Literal

import pytest
from physical_capture_fakes import PhysicalCase, baseline, observed_physical, physical_state
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.bodies.capture.contracts import CapturedBody
from backend_logic.roles.director.bodies.capture.pipeline import Pipe as BodyPipe
from backend_logic.roles.director.physical.capture import run as physical
from backend_logic.roles.director.physical.capture.contracts import Input, PhysicalContext
from backend_logic.roles.director.physical.capture.pipeline import Pipe as PhysicalPipe
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.compaction.automatic.probe.capture.pipeline import Pipe as ProbePipe
from backend_logic.sessions.compaction.automatic.probe.planning import run as planning
from backend_logic.sessions.compaction.automatic.probe.planning.contracts import PlannedProbe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry

type Failure = Literal["none", "planning", "owner", "entities", "bodies"]


@pytest.mark.parametrize(
    "case",
    (
        "no-front",
        "populated-control",
        "forced-other",
        "skip-first",
        "enriched-no-front",
        "enriched-focused-A",
    ),
)
@pytest.mark.parametrize("failure", ("none", "planning", "owner", "entities", "bodies"))
async def test_actual_runs_connect_private_draft_and_physical_children(
    monkeypatch: pytest.MonkeyPatch, case: PhysicalCase, failure: Failure
) -> None:
    state = physical_state(case)
    canonical = deepcopy(state)
    expected = observed_physical(case)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    input_trace: list[str] = []
    stages: list[str] = []
    plans: list[PlannedProbe] = []
    snapshots: list[PhysicalContext] = []
    body_returns: list[tuple[CapturedBody, ...]] = []
    real_plan, real_physical = planning.run, physical.run
    real_references = references.run
    reference_returns: list[References] = []

    def fronts(pipe: PhysicalPipe) -> PhysicalPipe:
        assert pipe.container.input is not None
        stages.append("fronts")
        pipe.container.labels = {
            front.label: front.front_id for front in pipe.container.input.front_state.fronts
        }
        pipe.container.fronts_indexed = True
        return pipe

    def owner(pipe: PhysicalPipe) -> PhysicalPipe:
        assert pipe.container.input is not None and pipe.container.fronts_indexed
        stages.append("owner")
        if failure == "owner":
            raise ValueError("synthetic owner failure")
        pipe.container.owner = next(
            (
                front
                for front in pipe.container.input.front_state.fronts
                if front.front_id == pipe.container.input.front_id
            ),
            None,
        )
        if pipe.container.owner is not None:
            assert pipe.container.labels[pipe.container.owner.label] == expected.owner_front_id
        pipe.container.owner_selected = True
        return pipe

    def actors(pipe: PhysicalPipe) -> PhysicalPipe:
        assert pipe.container.input is not None and pipe.container.owner_selected
        stages.append("actors")
        pipe.container.actors = {
            character.mind.name: identity
            for identity, character in pipe.container.input.characters.items()
        }
        pipe.container.actors_indexed = True
        return pipe

    def entities(pipe: PhysicalPipe) -> PhysicalPipe:
        assert pipe.container.input is not None and pipe.container.actors_indexed
        stages.append("entity-index")
        pipe.container.entities = {
            entity.key: entity
            for entity in pipe.container.input.durable_state.physical_entities.values()
        }
        pipe.container.entities_indexed = True
        return pipe

    def dimensions(pipe: PhysicalPipe) -> PhysicalPipe:
        assert pipe.container.entities_indexed
        stages.append("dimensions")
        for entity in expected.entities:
            assert pipe.container.entities[entity.key].entity_id == entity.entity_id
            pipe.container.allowed_dimensions[entity.key] = {
                dimension for dimension, _ in entity.dimensions
            }
        pipe.container.required_reads = list(expected.required_reads)
        pipe.container.dimensions_selected = True
        return pipe

    def capture_entities(pipe: PhysicalPipe) -> PhysicalPipe:
        assert pipe.container.dimensions_selected
        stages.append("entities")
        if failure == "entities":
            raise ValueError("synthetic entities failure")
        for entity in expected.entities:
            assert pipe.container.allowed_dimensions[entity.key] == {
                dimension for dimension, _ in entity.dimensions
            }
        assert tuple(pipe.container.required_reads) == expected.required_reads
        pipe.container.captured = list(expected.entities)
        pipe.container.entities_captured = True
        return pipe

    def bodies(pipe: BodyPipe) -> BodyPipe:
        assert pipe.container.input is not None and pipe.container.references is not None
        assert len(reference_returns) == 2
        assert pipe.container.references is reference_returns[1]
        assert lock.locked()
        stages.append("bodies")
        if failure == "bodies":
            raise ValueError("synthetic bodies failure")
        # Actual References return supplies both order/presence and public names.
        pipe.container.bodies = tuple(
            CapturedBody(
                identity,
                pipe.container.references.public(identity),
                pipe.container.input.characters[identity].body.outfit,
                pipe.container.input.characters[identity].body.physical_description,
            )
            for identity in pipe.container.references.present
        )
        body_returns.append(pipe.container.bodies)
        return pipe

    monkeypatch.setattr(PhysicalPipe, "index_fronts", fronts)
    monkeypatch.setattr(PhysicalPipe, "select_owner", owner)
    monkeypatch.setattr(PhysicalPipe, "index_actors", actors)
    monkeypatch.setattr(PhysicalPipe, "index_entities", entities)
    monkeypatch.setattr(PhysicalPipe, "select_dimensions", dimensions)
    monkeypatch.setattr(PhysicalPipe, "capture_entities", capture_entities)
    monkeypatch.setattr(BodyPipe, "capture_bodies", bodies)
    async with lock:
        prepared = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(case)))),
            input_filter=PassThrough(locks, input_trace),
            observer=Observer(locks, input_trace),
            new_operation_id=lambda: "synthetic-physical-rehearsal",
        )
        prepared_before = deepcopy(prepared)
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)

        def plan(candidate: InputDraft) -> PlannedProbe:
            assert candidate is draft and lock.locked()
            stages.append("planning")
            if failure == "planning":
                raise ValueError("synthetic planning failure")
            result = real_plan(candidate)
            plans.append(result)
            return result

        def physical_capture(candidate: Input) -> PhysicalContext:
            assert candidate.characters is draft.state.characters
            assert candidate.scene is draft.state.scene
            assert candidate.front_state is draft.state.front_state
            assert candidate.durable_state is draft.state.durable_state
            assert candidate.game_revision == draft.state.revision
            assert candidate.front_id == plans[0].focus_front
            assert lock.locked()
            stages.append("physical")
            result = real_physical(candidate)
            snapshots.append(result)
            return result

        def capture_references(candidate: ReferenceInput) -> References:
            assert candidate.characters is draft.state.characters
            assert candidate.scene is draft.state.scene
            assert lock.locked()
            result = real_references(candidate)
            reference_returns.append(result)
            return result

        monkeypatch.setattr(references, "run", capture_references)
        monkeypatch.setattr(planning, "run", plan)
        monkeypatch.setattr(physical, "run", physical_capture)
        order = [
            "planning",
            "physical",
            "fronts",
            "owner",
            "actors",
            "entity-index",
            "dimensions",
            "entities",
            "bodies",
        ]
        if failure == "none":
            actual = ProbePipe.get(draft).capture_planning().capture_physical().container
            assert actual.physical is not None
            assert actual.planning is plans[0]
            assert actual.physical is snapshots[0]
            assert actual.physical.bodies is body_returns[0]
            assert actual.physical == expected
            assert stages == order
        else:
            with pytest.raises(ValueError, match=f"synthetic {failure} failure"):
                ProbePipe.get(draft).capture_planning().capture_physical()
            assert stages == order[: order.index(failure) + 1]
            assert not snapshots and not body_returns
        assert state == canonical and prepared == prepared_before and draft == draft_before
        expected_references = (
            0 if failure == "planning" else 2 if failure in ("none", "bodies") else 1
        )
        assert len(reference_returns) == expected_references
        assert input_trace == ["submitted", "filter", "effective"]
        assert locks.session(state.session_id) is lock and lock.locked()
    assert locks.session(state.session_id) is lock and not lock.locked()
