"""Frozen Source observations, not a full probe/focus/turn differential.

Input slice: original .dumps/rewrite2/send-debug/segment05.py490–583 and declared
FrontBeat/Event defaults. Expected returns: segment05-result-02.json13–29,
130–175,285–329,439–483. No original imports, files, runtime or providers here.
Observed focus front is supplied, NOT recomputed by this test. History/probe
mutation, schemas, planning lines and message builders are outside this slice.
"""

from copy import deepcopy
from typing import Literal

import pytest

from backend_logic.roles.director.planning.decisions.capture import run as capturing
from backend_logic.roles.director.planning.decisions.capture.contracts import (
    CapturedDecision,
    DecisionContext,
    Input,
)
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.fronts.contracts import (
    FrontBeat,
    FrontEvent,
    FrontState,
    NarrativeFront,
    PendingDecision,
)
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.scene.contracts import Scene

type Case = Literal["no-front", "populated-control", "forced-other", "skip-first"]


def source_input_slice(case: Case) -> Input:
    c1, c2 = ActorId("C1"), ActorId("C2")
    state = FrontState(0, [], [], [], None)
    if case != "no-front":
        state.fronts = [
            NarrativeFront(
                "frontB",
                "Synthetic balcony",
                "A synthetic bell waits",
                [c2],
                "active",
                [],
                [
                    FrontBeat(
                        "beatB",
                        "Consider the bell",
                        "The bell question is settled",
                        "active",
                        [],
                        0,
                        6,
                        [],
                        [],
                        "",
                        [],
                    )
                ],
            ),
            NarrativeFront(
                "frontA",
                "Synthetic alcove",
                "A synthetic letter waits",
                [c1],
                "active",
                [],
                [
                    FrontBeat(
                        "beatA",
                        "Consider the letter",
                        "The letter question is settled",
                        "active",
                        [],
                        0,
                        6,
                        [],
                        [],
                        "",
                        [],
                    )
                ],
            ),
        ]
        state.events = [
            FrontEvent(
                "eventA",
                "frontA",
                ["frontA"],
                "observation",
                [],
                "Synthetic letter noticed",
                "The noticed letter",
                [c1],
                [],
                4,
            ),
            FrontEvent(
                "eventB",
                "frontB",
                ["frontB"],
                "observation",
                [],
                "Synthetic bell noticed",
                "The noticed bell",
                [c2],
                [],
                4,
            ),
            FrontEvent(
                "eventSilent",
                "frontA",
                ["frontA"],
                "observation",
                [],
                "Synthetic unreferenced observation",
                "",
                [c1],
                [],
                4,
            ),
        ]
        state.decisions = [
            PendingDecision(
                "localA", "frontA", c1, "Open the letter?", ["eventA"], "pending", None, ""
            ),
            PendingDecision(
                "localB", "frontB", c2, "Ring the bell?", ["eventB"], "pending", None, ""
            ),
            PendingDecision(
                "globalC1",
                None,
                c1,
                "Keep the letter?",
                ["eventA", "eventSilent"],
                "pending",
                None,
                "",
            ),
            PendingDecision(
                "globalC2", None, c2, "Leave the balcony?", ["eventB"], "pending", None, ""
            ),
        ]
    selected: str | None = None
    if case == "populated-control":
        selected = "frontA"
    elif case in {"forced-other", "skip-first"}:
        selected = "frontB"
    return Input(
        0,
        {
            c1: Character(
                Mind("Synthetic Ada", "synthetic personality", [], "synthetic alert"),
                Body("Synthetic Ada body", "synthetic appearance", "synthetic blue coat"),
            ),
            c2: Character(
                Mind("Synthetic Bo", "synthetic personality", [], "synthetic curious"),
                Body("Synthetic Bo body", "synthetic appearance", "synthetic red scarf"),
            ),
        },
        Scene(
            "Synthetic room",
            "synthetic noon",
            [c1, c2, "Player"],
            {"weather": "synthetic rain", "lamp": "synthetic lit"},
            {},
            {},
        ),
        state,
        DurableState(),
        selected,
    )


def observed_context(case: Case) -> DecisionContext:
    # Literal observations, not produced by the implementation being checked.
    c1, c2 = ActorId("C1"), ActorId("C2")
    if case == "no-front":
        return DecisionContext(
            0, 0, None, None, ((c1, "Synthetic Ada"), (c2, "Synthetic Bo")), (), ()
        )
    events = (("eventA", "The noticed letter"), ("eventB", "The noticed bell"), ("eventSilent", ""))
    if case == "populated-control":
        return DecisionContext(
            0,
            0,
            "frontA",
            "Synthetic alcove",
            ((c1, "Synthetic Ada"),),
            (
                CapturedDecision("localA", "frontA", c1, "Open the letter?", ("eventA",)),
                CapturedDecision(
                    "globalC1", None, c1, "Keep the letter?", ("eventA", "eventSilent")
                ),
            ),
            events,
        )
    return DecisionContext(
        0,
        0,
        "frontB",
        "Synthetic balcony",
        ((c2, "Synthetic Bo"),),
        (
            CapturedDecision("localB", "frontB", c2, "Ring the bell?", ("eventB",)),
            CapturedDecision("globalC2", None, c2, "Leave the balcony?", ("eventB",)),
        ),
        events,
    )


@pytest.mark.parametrize("case", ("no-front", "populated-control", "forced-other", "skip-first"))
def test_capture_matches_frozen_source_observation(case: Case) -> None:
    initial = source_input_slice(case)
    before = deepcopy(initial)
    actual = capturing.run(initial)
    expected = observed_context(case)
    assert actual == expected
    assert initial == before
    # Separate, after-baseline mutation of discarded inputs only; never world effects.
    for character in initial.characters.values():
        character.mind.name = "Changed after capture"
    for front in initial.front_state.fronts:
        front.label = "Changed front label"
        front.participants.clear()
    for decision in initial.front_state.decisions:
        decision.question = "Changed question"
        decision.depends_on.append("changed-dependency")
    for event in initial.front_state.events:
        event.public_reference = "Changed event label"
    assert actual == expected
