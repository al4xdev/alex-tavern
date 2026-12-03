"""Real preparation/draft and role composition; only focus selection is faked."""

from copy import deepcopy
from typing import Literal

import pytest
from probe_planning_fakes import Observer, PassThrough, make_state, submission
from test_director_capture_source_s5_observations import Case, observed_context, source_input_slice
from test_director_planning_source_s5_observations import (
    observed_direction_lines,
    observed_director_lines,
)

from backend_logic.roles.director.planning import run as role_planning
from backend_logic.roles.director.planning.contracts import Input as RoleInput
from backend_logic.roles.director.planning.contracts import PlanningContext
from backend_logic.sessions.compaction.automatic.probe.planning import run as probing
from backend_logic.sessions.compaction.automatic.probe.planning.pipeline import Pipe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId

type Failure = Literal["none", "actor", "front", "planning"]


@pytest.mark.parametrize("case", ("no-front", "populated-control", "forced-other", "skip-first"))
@pytest.mark.parametrize("failure", ("none", "actor", "front", "planning"))
async def test_actual_draft_return_flows_under_same_lock_to_role(
    monkeypatch: pytest.MonkeyPatch, case: Case, failure: Failure
) -> None:
    state = make_state(case)
    canonical_before = deepcopy(state)
    locks = LockRegistry()
    trace: list[str] = []
    lock = locks.session(state.session_id)
    expected_actor = (
        None if case == "skip-first" else ActorId("C2" if case == "forced-other" else "C1")
    )
    expected_front = source_input_slice(case).front_id
    real_planning = role_planning.run
    returned: list[PlanningContext] = []
    stages: list[str] = []

    async with lock:
        checked = checking.run(submission(case))
        prepared = await preparing.run(
            PrepareInput(state, checked),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-probe-operation",
        )
        prepared_before = deepcopy(prepared)
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)
        assert draft.move is prepared.move
        assert draft.state is not prepared.before
        assert draft.anchor is not prepared.anchor
        assert draft.state.history.inputs[-1].before is not draft.anchor
        assert draft.state.history.current_turn_number == draft.turn_number == 5
        assert draft.checkpoint is None
        assert draft.base_revision == draft.state.revision == 0
        assert len(draft.state.history.inputs[-1].records) == (0 if case == "skip-first" else 1)

        def actor(pipe: Pipe) -> Pipe:
            assert pipe.container.input is draft
            assert locks.session(state.session_id) is lock
            assert lock.locked()
            stages.append("actor")
            if failure == "actor":
                raise ValueError("synthetic actor failure")
            pipe.container.actor = expected_actor
            pipe.container.actor_selected = True
            return pipe

        def front(pipe: Pipe) -> Pipe:
            assert pipe.container.input is draft
            assert pipe.container.actor_selected
            assert pipe.container.actor == expected_actor
            assert lock.locked()
            stages.append("front")
            if failure == "front":
                raise ValueError("synthetic front failure")
            pipe.container.front = expected_front
            pipe.container.front_selected = True
            return pipe

        def planning(candidate: RoleInput) -> PlanningContext:
            assert candidate.capture.characters is draft.state.characters
            assert candidate.capture.scene is draft.state.scene
            assert candidate.capture.front_state is draft.state.front_state
            assert candidate.capture.durable_state is draft.state.durable_state
            assert candidate.capture.game_revision == draft.state.revision
            assert candidate.capture.front_id == expected_front
            assert candidate.direction is draft.state.direction
            assert candidate.extra_context == ()
            assert lock.locked()
            stages.append("planning")
            if failure == "planning":
                raise ValueError("synthetic planning failure")
            result = real_planning(candidate)
            returned.append(result)
            return result

        monkeypatch.setattr(Pipe, "select_actor", actor)
        monkeypatch.setattr(Pipe, "select_front", front)
        monkeypatch.setattr(role_planning, "run", planning)
        if failure == "none":
            actual = probing.run(draft)
            assert actual.focus_actor == expected_actor
            assert actual.focus_front == expected_front
            assert actual.planning is returned[0]
            assert actual.planning.decision_context == observed_context(case)
            assert actual.planning.director_lines == observed_director_lines(case)
            assert actual.planning.direction_lines == observed_direction_lines(case)
            assert stages == ["actor", "front", "planning"]
        else:
            with pytest.raises(ValueError, match=f"synthetic {failure} failure"):
                probing.run(draft)
            expected_stages = ["actor", "front", "planning"]
            assert stages == expected_stages[: expected_stages.index(failure) + 1]
            assert not returned
        assert lock.locked()
        assert state == canonical_before
        assert prepared == prepared_before
        assert draft == draft_before
        assert trace == ["submitted", "filter", "effective"]
    assert locks.session(state.session_id) is lock
    assert not lock.locked()
