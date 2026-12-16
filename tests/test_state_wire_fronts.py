"""Fronts codec: a populated front state round-trips; closed vocabularies are enforced."""

import json

import pytest
from session_state_fakes import case

from backend_logic.sessions.state.wire.fronts import decode_front_state, encode_front_state
from backend_logic.storage.wire import WireError
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import (
    FrontBeat,
    FrontEvent,
    FrontState,
    NarrativeFront,
    PendingDecision,
)
from backend_logic.world.physical.receipts import PhysicalCondition, PhysicalReceipt


def populated() -> FrontState:
    condition = PhysicalCondition("door", "aperture", "open", "attained")
    beat = FrontBeat(
        "b1", "open the door", "door open", "active", ["e1"], 1, 6, [condition], [], "", []
    )
    receipt = PhysicalReceipt(
        "transition", "door", "door", "passage", "aperture", "closed", "open", "u2", "t1", 2
    )
    return FrontState(
        3,
        [
            NarrativeFront(
                "f1", "Escape", "locked in", [ActorId("C1")], "active", ["door.aperture"], [beat]
            )
        ],
        [
            FrontEvent(
                "e1",
                "f1",
                ["f1"],
                "physical_outcome",
                [receipt],
                "it opens",
                "the door",
                [ActorId("C1")],
                [],
                2,
            )
        ],
        [PendingDecision("d1", "f1", ActorId("C2"), "follow?", ["e1"], "pending", None, "")],
        "f1",
    )


def test_populated_front_state_round_trips_in_source_order() -> None:
    wire = encode_front_state(populated())
    assert decode_front_state(wire, "front_state") == populated()
    assert list(wire) == ["revision", "fronts", "events", "decisions", "scheduler_cursor"]
    again = encode_front_state(decode_front_state(wire, "front_state"))
    assert json.dumps(again) == json.dumps(wire)


def test_the_fixture_front_wire_round_trips() -> None:
    sample = case("fronts", 1, "private")
    document = sample.document["front_state"]
    assert decode_front_state(document, "front_state") == sample.state.front_state
    assert json.dumps(encode_front_state(sample.state.front_state)) == json.dumps(document)


def test_closed_vocabularies_and_unknown_fields() -> None:
    wire = encode_front_state(populated())
    fronts = wire["fronts"]
    assert isinstance(fronts, list) and isinstance(fronts[0], dict)
    fronts[0]["status"] = "paused"
    with pytest.raises(WireError, match="front status"):
        decode_front_state(wire, "front_state")
    fronts[0]["status"] = "active"
    wire["extra"] = 1
    # The Source raised "Unknown fields in front_state" too (S20 case 5k).
    with pytest.raises(WireError, match="unknown"):
        decode_front_state(wire, "front_state")
