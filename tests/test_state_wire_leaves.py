"""Leaf record codecs against the complete finite schema35 document (session_state_fakes).

Each pair must decode the authored wire to the authored typed value and encode it back to
the identical wire, key order included. Strictness checks cover the Source coercions that
D refuses (S20 spec 5e-5h).
"""

import json
from copy import deepcopy

import pytest
from session_state_fakes import case

from backend_logic.sessions.state.wire.characters import (
    decode_characters,
    decode_control,
    encode_characters,
    encode_control,
)
from backend_logic.sessions.state.wire.direction import decode_direction, encode_direction
from backend_logic.sessions.state.wire.perspective import (
    decode_dispositions,
    decode_perspectives,
    encode_dispositions,
    encode_perspectives,
)
from backend_logic.sessions.state.wire.scene import decode_scene, encode_scene
from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import WireError
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.disposition import Disposition, Dispositions
from backend_logic.world.direction.contracts import Act, Direction
from backend_logic.world.scene.contracts import Scene


def text(value: JsonValue) -> str:
    # Order-sensitive comparison: the encoders own the declared key order.
    return json.dumps(value, ensure_ascii=False)


def test_leaves_round_trip_the_authored_document() -> None:
    sample = case("leaf", 3, "private memory")
    document, state = sample.document, sample.state
    assert decode_characters(document["characters"], "characters") == state.characters
    assert text(encode_characters(state.characters)) == text(document["characters"])
    assert decode_control(document["player"], "player") == state.control
    assert text(encode_control(state.control)) == text(document["player"])
    assert decode_scene(document["scene"], "scene") == state.scene
    assert text(encode_scene(state.scene)) == text(document["scene"])
    perspectives = document["character_perspectives"]
    assert decode_perspectives(perspectives, "p") == state.character_perspectives
    assert text(encode_perspectives(state.character_perspectives)) == text(perspectives)
    assert decode_dispositions(document["dispositions"], "d") == state.dispositions
    assert text(encode_dispositions(state.dispositions)) == text(document["dispositions"])
    assert decode_direction(document["roteiro"], "roteiro") is None
    assert encode_direction(None) is None


def test_populated_scene_direction_and_dispositions_round_trip() -> None:
    scene = Scene(
        "Hall",
        "dusk",
        [ActorId("C1"), ActorId("C2"), "Player"],
        {"weather": "rain"},
        {"bar": ["door"], "door": []},
        {ActorId("C1"): "bar", ActorId("C2"): "door"},
    )
    assert decode_scene(encode_scene(scene), "scene") == scene
    assert decode_scene(encode_scene(scene), "scene").present_characters[2] == "Player"
    direction = Direction("premise", [Act("a1", "open", "door", 3, "storm")], 1, 4)
    assert decode_direction(encode_direction(direction), "roteiro") == direction
    dispositions = Dispositions(
        {ActorId("C1"): {ActorId("C2"): {"trust": Disposition(0.0, 0.5, 0.1)}}}
    )
    wire = encode_dispositions(dispositions)
    assert '"baseline": 0.0' in text(wire)
    assert decode_dispositions(wire, "d") == dispositions


@pytest.mark.parametrize(
    ("mutate", "where"),
    [
        (lambda d: d["characters"]["C1"]["mind"].update(extra=1), "unknown"),
        (lambda d: d["characters"]["C1"]["mind"].update(personality=3), "string"),
        (lambda d: d["characters"]["C1"]["body"].pop("outfit"), "missing"),
        (lambda d: d["scene"].update(zones=[]), "object"),
        (lambda d: d["character_perspectives"]["C1"].update(initialized_turn=True), "integer"),
        (lambda d: d["character_perspectives"]["C1"].update(memory_through_turn="1"), "integer"),
    ],
)
def test_strict_shape_refuses_what_the_source_coerced_or_ignored(
    mutate: object, where: str
) -> None:
    document = deepcopy(case("leaf", 3, "private memory").document)
    assert callable(mutate)
    mutate(document)
    with pytest.raises(WireError, match=where) as caught:
        decode_characters(document["characters"], "characters")
        decode_scene(document["scene"], "scene")
        decode_perspectives(document["character_perspectives"], "character_perspectives")
    # Errors carry paths and shapes only, never persisted (possibly private) text.
    assert "private memory" not in str(caught.value)


def test_disposition_scalars_must_be_json_floats() -> None:
    for bad in ("0.5", 1, True):
        wire: JsonValue = {
            "per_dyad": {"C1": {"C2": {"trust": {"baseline": 0.0, "value": bad, "gravity": 0.1}}}}
        }
        with pytest.raises(WireError, match="float"):
            decode_dispositions(wire, "dispositions")
