"""Real focus selection after check/prepare/draft, not a Source full-turn replay.

Compare focus/decision context/planning lines only. D schema35 retains empty logical
input5 on skip; Source appends zero records. History schemas, stable C1 authorship
versus Source Player, and provisional ticks are intentionally not normalized.
Focus for estimation is neither response-speaker routing nor speech authorization.
"""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from probe_planning_fakes import Observer, PassThrough, make_state, submission
from test_director_capture_source_s5_observations import Case, observed_context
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
from backend_logic.world.fronts.validate import run as validating
from backend_logic.world.fronts.validate.contracts import Input as GraphInput

type Branch = Literal[
    "source",
    "no-actor-no-active",
    "actor-without-front",
    "narrator-force",
    "registered-force-skip",
    "invalid-graph-source-guard-ordering",
]


@pytest.mark.parametrize(
    ("case", "branch", "expected_actor", "expected_front"),
    (
        ("no-front", "source", ActorId("C1"), None),
        ("populated-control", "source", ActorId("C1"), "frontA"),
        ("forced-other", "source", ActorId("C2"), "frontB"),
        ("skip-first", "source", None, "frontB"),
        ("skip-first", "no-actor-no-active", None, None),
        ("populated-control", "actor-without-front", ActorId("C1"), None),
        ("populated-control", "narrator-force", ActorId("C1"), "frontA"),
        ("skip-first", "registered-force-skip", ActorId("C2"), "frontB"),
        (
            "populated-control",
            "invalid-graph-source-guard-ordering",
            ActorId("C1"),
            None,
        ),
    ),
)
async def test_real_focus_from_locked_draft(
    monkeypatch: pytest.MonkeyPatch,
    case: Case,
    branch: Branch,
    expected_actor: ActorId | None,
    expected_front: str | None,
) -> None:
    state = make_state(case)
    move = submission(case)
    if branch == "no-actor-no-active":
        # A suspended front must also suspend its pending beat. Keeping active
        # beats here would be an invalid graph, not a no-active-front success.
        for front in state.front_state.fronts:
            front.status = "suspended"
            for beat in front.beats:
                beat.status = "suspended"
    elif branch == "actor-without-front":
        front = state.front_state.fronts[1]
        assert front.front_id == "frontA"
        front.status = "suspended"
        for beat in front.beats:
            beat.status = "suspended"
    elif branch == "narrator-force":
        move = replace(move, force_speaker="Narrator")
    elif branch == "registered-force-skip":
        move = replace(move, force_speaker="C2")
    elif branch == "invalid-graph-source-guard-ordering":
        state.front_state.fronts[0].participants.append(ActorId("C1"))

    graph = GraphInput(state.front_state, frozenset(state.characters), frozenset())
    if branch == "invalid-graph-source-guard-ordering":
        # Deliberately invalid graph: only a diagnostic of Source guard order,
        # never a claim that whole-graph admission accepts this fixture.
        with pytest.raises(ValueError):
            validating.run(graph)
    else:
        validating.run(graph)

    canonical_before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    real_planning = role_planning.run
    returned: list[PlanningContext] = []

    async with lock:
        checked = checking.run(move)
        prepared = await preparing.run(
            PrepareInput(state, checked),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-focus-operation",
        )
        prepared_before = deepcopy(prepared)
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)
        anchor_before = deepcopy(draft.anchor)
        assert draft.move is prepared.move
        assert draft.state is not prepared.before
        assert draft.anchor is not prepared.anchor
        assert draft.state.history.inputs[-1].before is not draft.anchor
        assert draft.state.history.current_turn_number == draft.turn_number == 5
        assert draft.checkpoint is None
        assert draft.base_revision == draft.state.revision == state.revision == 0
        assert len(draft.state.history.inputs[-1].records) == (0 if move.skip else 1)
        draft.state.history.validate()
        unselected = Pipe.get(draft)
        with pytest.raises(RuntimeError, match="actor selection before front selection"):
            unselected.select_front()
        assert not unselected.container.front_selected

        def planning(candidate: RoleInput) -> PlanningContext:
            assert locks.session(state.session_id) is lock
            assert lock.locked()
            assert candidate.capture.characters is draft.state.characters
            assert candidate.capture.scene is draft.state.scene
            assert candidate.capture.front_state is draft.state.front_state
            assert candidate.capture.durable_state is draft.state.durable_state
            assert candidate.capture.game_revision == draft.state.revision
            assert candidate.capture.front_id == expected_front
            assert candidate.direction is draft.state.direction
            assert candidate.extra_context == ()
            trace.append("planning")
            result = real_planning(candidate)
            returned.append(result)
            return result

        monkeypatch.setattr(role_planning, "run", planning)
        if branch == "invalid-graph-source-guard-ordering":
            with pytest.raises(ValueError, match="Actor has multiple active front assignments"):
                probing.run(draft)
            assert not returned
            assert trace == ["submitted", "filter", "effective"]
        else:
            actual = probing.run(draft)
            assert actual.focus_actor == expected_actor
            if expected_actor is not None:
                # Identity, not a union cast/reconstructed string: registered
                # force returns the cast's own canonical key.
                canonical_key = next(key for key in draft.state.characters if key == expected_actor)
                assert actual.focus_actor is canonical_key
            assert actual.focus_front == expected_front
            assert actual.planning is returned[0]
            if branch == "source":
                assert actual.planning.decision_context == observed_context(case)
                assert actual.planning.director_lines == observed_director_lines(case)
                assert actual.planning.direction_lines == observed_direction_lines(case)
            assert trace == ["submitted", "filter", "effective", "planning"]
        assert state == canonical_before
        assert prepared == prepared_before
        assert draft == draft_before
        assert draft.anchor == anchor_before
        assert lock.locked()
    assert locks.session(state.session_id) is lock
    assert not lock.locked()


def test_selectors_reject_missing_stages() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="input before actor selection"):
        pipe.select_actor()
    with pytest.raises(RuntimeError, match="actor selection before front selection"):
        pipe.select_front()
    assert not pipe.container.actor_selected
    assert not pipe.container.front_selected
    assert pipe.container.matches == []
