"""Source S6 observations through actual D check/prepare/draft and probe prefix.

Source schema32 history/authorship/ticks differ from D schema35. This compares
only the captured fields, not full state parity or a complete registry validator.
The typed fixture constructs canonical values explicitly; graph checks cannot
prove registry/provenance admission. No Source execution or imports occur here.
"""

from copy import deepcopy

import pytest
from physical_capture_fakes import PhysicalCase, baseline, observed_physical, physical_state
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.bodies.capture import run as bodies
from backend_logic.roles.director.bodies.capture.contracts import CapturedBody
from backend_logic.roles.director.bodies.capture.contracts import Input as BodyInput
from backend_logic.roles.director.physical.capture import run as physical
from backend_logic.roles.director.physical.capture.contracts import Input, PhysicalContext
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
from backend_logic.world.characters.contracts import ActorId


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
async def test_actual_probe_matches_every_literal_s6_capture_field(
    monkeypatch: pytest.MonkeyPatch, case: PhysicalCase
) -> None:
    state = physical_state(case)
    canonical = deepcopy(state)
    expected = observed_physical(case)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    stages: list[str] = []
    plans: list[PlannedProbe] = []
    physical_returns: list[PhysicalContext] = []
    body_returns: list[tuple[CapturedBody, ...]] = []
    reference_returns: list[References] = []
    real_plan, real_physical, real_bodies, real_references = (
        planning.run,
        physical.run,
        bodies.run,
        references.run,
    )
    async with lock:
        checked = checking.run(submission(baseline(case)))
        checked_before = deepcopy(checked)
        prepared = await preparing.run(
            PrepareInput(state, checked),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s6-observation",
        )
        prepared_before = deepcopy(prepared)
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)

        def plan(candidate: InputDraft) -> PlannedProbe:
            assert candidate is draft and lock.locked()
            stages.append("planning")
            result = real_plan(candidate)
            plans.append(result)
            return result

        def capture_physical(candidate: Input) -> PhysicalContext:
            assert candidate.characters is draft.state.characters
            assert candidate.scene is draft.state.scene
            assert candidate.front_state is draft.state.front_state
            assert candidate.durable_state is draft.state.durable_state
            assert candidate.front_id == plans[0].focus_front
            assert lock.locked()
            stages.append("physical")
            result = real_physical(candidate)
            physical_returns.append(result)
            return result

        def capture_bodies(candidate: BodyInput) -> tuple[CapturedBody, ...]:
            assert candidate.characters is draft.state.characters
            assert candidate.scene is draft.state.scene and lock.locked()
            stages.append("bodies")
            result = real_bodies(candidate)
            body_returns.append(result)
            return result

        def capture_references(candidate: ReferenceInput) -> References:
            assert candidate.characters is draft.state.characters
            assert candidate.scene is draft.state.scene and lock.locked()
            stages.append("references")
            result = real_references(candidate)
            reference_returns.append(result)
            return result

        monkeypatch.setattr(planning, "run", plan)
        monkeypatch.setattr(physical, "run", capture_physical)
        monkeypatch.setattr(bodies, "run", capture_bodies)
        monkeypatch.setattr(references, "run", capture_references)
        # S6 stops before local capture; S7 owns the subsequently extended full run.
        actual = ProbePipe.get(draft).capture_planning().capture_physical().container
        assert actual.physical is not None
        assert actual.planning is plans[0]
        assert actual.physical is physical_returns[0]
        assert actual.physical.bodies is body_returns[0]
        # Dataclass equality includes every entity identity, dimension/state pair,
        # provenance field, required-read order, actor pair, tag and body field.
        assert actual.physical == expected
        assert stages == ["planning", "references", "physical", "bodies", "references"]
        assert len(reference_returns) == 2
        assert trace == ["submitted", "filter", "effective"]
        assert state == canonical and checked == checked_before
        assert prepared == prepared_before and draft == draft_before
        assert locks.session(state.session_id) is lock and lock.locked()

        # Mutation happens only AFTER baseline equality, on this discarded draft.
        draft.state.characters[ActorId("C1")].mind.name = "changed diagnostic name"
        draft.state.characters[ActorId("C1")].body.outfit = "changed diagnostic outfit"
        draft.state.scene.present_characters.clear()
        draft.state.scene.physical_facts.clear()
        for entity in draft.state.durable_state.physical_entities.values():
            entity.key = "changed diagnostic key"
            entity.registered_update_id = "changed diagnostic registration"
            if entity.kind == "passage" and "aperture" in entity.dimensions:
                entity.dimensions["aperture"].state = "open"
                entity.dimensions["aperture"].updated_transition_id = "changed transition"
        assert actual.physical == expected
        assert state == canonical and checked == checked_before and prepared == prepared_before
    assert locks.session(state.session_id) is lock and not lock.locked()
