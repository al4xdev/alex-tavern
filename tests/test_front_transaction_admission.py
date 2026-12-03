"""Whole-input front admission against ref narrative_fronts.admit_front_transaction (393-417)."""

from copy import deepcopy
from dataclasses import replace

import pytest

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.admit import run as admitting
from backend_logic.world.fronts.admit.contracts import Input
from backend_logic.world.fronts.contracts import FrontBeat, FrontEvent, FrontState, NarrativeFront


def _state(revision: int) -> FrontState:
    c1 = ActorId("C1")
    beat = FrontBeat("beatA", "Observe", "Evidence", "active", ["e1"], 0, 6, [], [], "", [])
    front = NarrativeFront("A", "Alcove", "Waiting", [c1], "active", [], [beat])
    event = FrontEvent("e1", "A", ["A"], "observation", [], "Observed", "pub", [c1], [], 1)
    return FrontState(revision, [front], [event], [], None)


def _input(current: FrontState, draft: FrontState) -> Input:
    return Input(
        current=current,
        draft=draft,
        expected_revision=current.revision,
        expected_draft_revision=draft.revision,
        character_ids=frozenset({ActorId("C1")}),
        fact_references=frozenset(),
    )


def test_publication_advances_current_revision_exactly_once() -> None:
    current = _state(3)
    # Planner subdrafts may have advanced the draft token; it is not rebased.
    draft = _state(5)
    draft.fronts[0].beats[0].resolutions_elapsed = 1
    before = (deepcopy(current), deepcopy(draft))
    accepted = admitting.run(_input(current, draft))
    assert accepted.revision == 4
    assert accepted.fronts[0].beats[0].resolutions_elapsed == 1
    assert (current, draft) == before
    assert accepted is not draft


def test_unchanged_input_still_advances_revision() -> None:
    # Ref runner._publish_turn admits every committed input, so revision moves 0 -> 1
    # even when the turn staged no front work.
    accepted = admitting.run(_input(_state(0), _state(0)))
    assert accepted.revision == 1


def test_stale_tokens_are_rejected() -> None:
    current, draft = _state(2), _state(2)
    with pytest.raises(ValueError, match="Stale front transaction"):
        admitting.run(replace(_input(current, draft), expected_revision=1))
    with pytest.raises(ValueError, match="Stale front transaction"):
        admitting.run(replace(_input(current, draft), expected_draft_revision=3))
    with pytest.raises(ValueError, match="Invalid expected front revision"):
        admitting.run(replace(_input(current, draft), expected_revision=-1))


def test_history_rewrites_are_rejected() -> None:
    current = _state(0)
    erased = _state(0)
    erased.events[0].content = "Rewritten"
    with pytest.raises(ValueError, match="Accepted event payload cannot be rewritten"):
        admitting.run(_input(current, erased))
    regressed = _state(0)
    current.fronts[0].beats[0].resolutions_elapsed = 2
    with pytest.raises(ValueError, match="Accepted resolution count cannot regress"):
        admitting.run(_input(current, regressed))
