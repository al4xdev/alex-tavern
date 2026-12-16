"""Physical codec: every entity kind, receipts and conditions, and the refusals."""

import json
from copy import deepcopy

import pytest

from backend_logic.sessions.state.wire.physical import (
    decode_condition,
    decode_durable_state,
    decode_receipt,
    encode_condition,
    encode_durable_state,
    encode_receipt,
)
from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import WireError
from backend_logic.world.physical.contracts import (
    ActorEntity,
    ContainerEntity,
    DurableState,
    ObjectEntity,
    PassageEntity,
    PhysicalValue,
    StructureEntity,
)
from backend_logic.world.physical.receipts import PhysicalCondition, PhysicalReceipt


def state() -> DurableState:
    return DurableState(
        {
            "C1": ActorEntity(
                "C1", "ana", None, 0, "boot", {"vitality": PhysicalValue("active", 0, "boot", None)}
            ),
            "door": PassageEntity(
                "door",
                "door",
                "hall",
                1,
                "u1",
                {
                    "aperture": PhysicalValue("closed", 1, "u1", None),
                    "security": PhysicalValue("locked", 2, "u2", "t1"),
                },
            ),
            "chest": ContainerEntity(
                "chest", "chest", None, 1, "u1", {"aperture": PhysicalValue("open", 1, "u1", None)}
            ),
            "lamp": ObjectEntity(
                "lamp",
                "lamp",
                None,
                1,
                "u1",
                {
                    "integrity": PhysicalValue("intact", 1, "u1", None),
                    "resource": PhysicalValue("ready", 1, "u1", None),
                },
            ),
            "wall": StructureEntity(
                "wall",
                "wall",
                None,
                1,
                "u1",
                {"integrity": PhysicalValue("damaged", 3, "u3", "t2")},
            ),
        }
    )


def test_every_kind_round_trips_with_source_key_order() -> None:
    wire = encode_durable_state(state())
    assert decode_durable_state(wire, "durable_state") == state()
    entity = wire["physical_entities"]
    assert isinstance(entity, dict) and isinstance(entity["door"], dict)
    assert list(entity["door"]) == [
        "entity_id",
        "key",
        "kind",
        "scene_key",
        "registered_turn_number",
        "registered_update_id",
        "dimensions",
    ]
    assert entity["door"]["kind"] == "passage"
    assert json.dumps(encode_durable_state(decode_durable_state(wire, "d"))) == json.dumps(wire)


def mutated(path: tuple[str, ...], key: str, value: JsonValue) -> JsonValue:
    wire: JsonValue = deepcopy(encode_durable_state(state()))
    target = wire
    for step in path:
        assert isinstance(target, dict)
        target = target[step]
    assert isinstance(target, dict)
    if value is None and key.startswith("-"):
        del target[key[1:]]
    else:
        target[key] = value
    return wire


@pytest.mark.parametrize(
    ("wire", "message"),
    [
        (mutated(("physical_entities",), "other", None), "object"),
        (mutated(("physical_entities", "door"), "entity_id", "gate"), "does not match"),
        (mutated(("physical_entities", "door"), "kind", "portal"), "physical kind"),
        (
            mutated(("physical_entities", "C1", "dimensions"), "integrity", None),
            "not allowed",
        ),
        (mutated(("physical_entities", "chest", "dimensions"), "-aperture", None), "missing"),
        (
            mutated(("physical_entities", "door", "dimensions", "aperture"), "state", "locked"),
            "aperture state",
        ),
        (
            mutated(("physical_entities", "wall"), "registered_turn_number", True),
            "integer",
        ),
        (mutated(("physical_entities", "lamp"), "extra", 1), "unknown"),
    ],
)
def test_refusals(wire: JsonValue, message: str) -> None:
    with pytest.raises(WireError, match=message):
        decode_durable_state(wire, "durable_state")


def test_receipt_and_condition_round_trip_and_closed_vocabularies() -> None:
    receipt = PhysicalReceipt(
        "transition", "door", "door", "passage", "security", "locked", "unlocked", "u2", "t1", 2
    )
    assert decode_receipt(encode_receipt(receipt), "r") == receipt
    registration = PhysicalReceipt(
        "registration", "lamp", "lamp", "object", "integrity", None, "intact", "u1", None, 1
    )
    assert decode_receipt(encode_receipt(registration), "r") == registration
    condition = PhysicalCondition("door", "aperture", "open", "attained")
    assert decode_condition(encode_condition(condition), "c") == condition
    bad = encode_receipt(receipt)
    bad["change_kind"] = "teleport"
    with pytest.raises(WireError, match="registration or transition"):
        decode_receipt(bad, "r")
    wrong = encode_condition(condition)
    wrong["state"] = "ajarish"
    with pytest.raises(WireError, match="physical state"):
        decode_condition(wrong, "c")
