"""Presence admission and front reconciliation (S24 spec cases 1, 2, 3 and 5)."""

import pytest

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import (
    FrontBeat,
    FrontState,
    NarrativeFront,
    PendingDecision,
)
from backend_logic.world.fronts.presence import run as reconciling
from backend_logic.world.fronts.presence.contracts import LEFT_THE_SCENE
from backend_logic.world.fronts.presence.contracts import Input as FrontsInput
from backend_logic.world.scene.presence import run as admitting
from backend_logic.world.scene.presence.contracts import Input

C1, C2, C3 = ActorId("C1"), ActorId("C2"), ActorId("C3")
CAST = (C1, C2, C3)


def admit(requested: list[str]) -> list[str]:
    return [str(item) for item in admitting.run(Input(requested, CAST, C1))]


def test_valid_presence_is_returned_as_a_new_list() -> None:
    requested = ["C1", "C3", "Player"]
    assert admit(requested) == requested
    assert admitting.run(Input(requested, CAST, C1)) is not requested


@pytest.mark.parametrize(
    ("requested", "message"),
    [
        ([], "cannot be empty"),
        (["C1", "C2"], 'exactly one "Player" marker'),
        (["Player", "C1"], 'exactly one "Player" marker'),
        (["C1", "C1", "Player"], "duplicate character IDs"),
        (["C1", "C9", "Player"], "unknown character IDs"),
        (["C2", "C1", "Player"], "canonical order"),
        (["C2", "Player"], "controlled character must always be present"),
    ],
)
def test_presence_refusals(requested: list[str], message: str) -> None:
    with pytest.raises(ValueError, match=message) as caught:
        admit(requested)
    # Divergence from the Source: the offending ids are not echoed.
    assert "C9" not in str(caught.value)


def beat(identity: str) -> FrontBeat:
    return FrontBeat(identity, "goal", "exit", "active", [], 0, 6, [], [], "", [])


def fronts() -> FrontState:
    return FrontState(
        4,
        [
            NarrativeFront("f1", "one", "s", [C1, C2], "active", [], [beat("b1")]),
            NarrativeFront("f2", "two", "s", [C3], "active", [], [beat("b2")]),
            NarrativeFront("f3", "three", "s", [C2], "closed", [], []),
        ],
        [],
        [
            PendingDecision("d1", "f1", C2, "q", [], "pending", None, ""),
            PendingDecision("d2", None, C3, "q", [], "pending", "e9", ""),
            PendingDecision("d3", None, C1, "q", [], "pending", None, ""),
        ],
        "f1",
    )


def test_absent_actors_leave_open_fronts_and_their_pending_decisions() -> None:
    before = fronts()
    after = reconciling.run(FrontsInput(before, frozenset({"C1", "Player"})))
    assert before == fronts()
    assert after.revision == 5
    one, two, three = after.fronts
    assert (one.participants, one.status, one.beats[0].status) == ([C1], "active", "active")
    # Emptied active front is suspended with its active beats (Source suspend_front).
    assert (two.participants, two.status, two.beats[0].status) == ([], "suspended", "suspended")
    # A closed front keeps its absentees.
    assert three.participants == [C2]
    d1, d2, d3 = after.decisions
    assert (d1.status, d1.reason, d1.resolution_event_id) == ("invalidated", LEFT_THE_SCENE, None)
    assert (d2.status, d2.resolution_event_id) == ("invalidated", None)
    assert d3.status == "pending"


def test_unchanged_presence_keeps_the_front_revision() -> None:
    after = reconciling.run(FrontsInput(fronts(), frozenset({"C1", "C2", "C3", "Player"})))
    assert after == fronts() and after.revision == 4
