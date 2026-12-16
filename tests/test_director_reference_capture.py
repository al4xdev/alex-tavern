"""Exact Source23–52 admission rules, exercised only against destination runs."""

from copy import deepcopy
from dataclasses import FrozenInstanceError

import pytest

from backend_logic.roles.director.references.capture import run as capturing
from backend_logic.roles.director.references.capture.contracts import Input
from backend_logic.roles.director.references.capture.pipeline import Pipe
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.scene.contracts import Scene


def fixture() -> Input:
    return Input(
        {
            ActorId("C1"): Character(Mind(" Ada ", "", [], ""), Body("body one", "", "")),
            ActorId("C2"): Character(Mind("Ada", "", [], ""), Body("body two", "", "")),
            ActorId("C3"): Character(Mind("ada", "", [], ""), Body("body three", "", "")),
        },
        Scene("", "", [ActorId("C3"), "Player", ActorId("C1"), ActorId("C3")], {}, {}, {}),
    )


def test_exact_names_cast_order_absence_and_detached_result() -> None:
    initial = fixture()
    # Reference capture is not full Scene admission: duplicate/reordered presence
    # and the sentinel's position do not add constraints beyond Source23–52.
    initial.scene.positions[ActorId("C2")] = "unspecified zone"
    before = deepcopy(initial)
    result = capturing.run(initial)
    assert initial == before
    assert result.actors == (
        (ActorId("C1"), " Ada "),
        (ActorId("C2"), "Ada"),
        (ActorId("C3"), "ada"),
    )
    assert result.present == (ActorId("C1"), ActorId("C3"))
    assert result.public("C2") == "Ada"
    for unknown in ("c1", "C1 ", "Ada", "Player", "missing"):
        with pytest.raises(ValueError, match="Unknown canonical actor reference"):
            result.public(unknown)
    initial.characters[ActorId("C1")].mind.name = "Changed"
    initial.characters.clear()
    initial.scene.present_characters.clear()
    initial.scene.positions.clear()
    assert result.public("C1") == " Ada "
    assert result.present == (ActorId("C1"), ActorId("C3"))
    with pytest.raises(FrozenInstanceError):
        result.__setattr__("present", ())


@pytest.mark.parametrize("name", ("", " \t\n", "Player", "Narrator", " Ada "))
def test_absent_actor_names_are_also_admitted(name: str) -> None:
    initial = fixture()
    initial.characters[ActorId("C2")].mind.name = name
    before = deepcopy(initial)
    pipe = Pipe.get(initial)
    with pytest.raises(ValueError, match="Missing, ambiguous or reserved"):
        pipe.capture_names()
    assert not pipe.container.names_checked
    assert not pipe.container.presence_selected
    assert not pipe.container.scene_checked
    assert initial == before
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_runtime_nonstring_name_and_string_subclass() -> None:
    initial = fixture()
    object.__setattr__(initial.characters[ActorId("C2")].mind, "name", 7)
    with pytest.raises(ValueError, match="Missing, ambiguous or reserved"):
        capturing.run(initial)

    class Name(str):
        pass

    initial.characters[ActorId("C2")].mind.name = Name("Narrator ")
    assert capturing.run(initial).public("C2") == "Narrator "


@pytest.mark.parametrize("position", (False, True))
@pytest.mark.parametrize("identity", ("missing", "Player"))
def test_unknown_scene_ids_and_position_sentinel(position: bool, identity: str) -> None:
    initial = fixture()
    if position:
        initial.scene.positions[ActorId(identity)] = "somewhere"
    else:
        initial.scene.present_characters.append(ActorId(identity))
    before = deepcopy(initial)
    pipe = Pipe.get(initial).capture_names().select_present()
    if not position and identity == "Player":
        pipe.validate_scene()
        assert pipe.materialize().present == (ActorId("C1"), ActorId("C3"))
    else:
        with pytest.raises(ValueError, match="Unknown canonical actor reference"):
            pipe.validate_scene()
        assert pipe.container.names_checked
        assert pipe.container.presence_selected
        assert not pipe.container.scene_checked
        with pytest.raises(RuntimeError):
            pipe.materialize()
    assert initial == before


def test_empty_cast_and_stage_guards() -> None:
    result = capturing.run(Input({}, Scene("", "", ["Player"], {}, {}, {})))
    assert result.actors == ()
    assert result.present == ()
    with pytest.raises(RuntimeError):
        Pipe().capture_names()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).select_present()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).validate_scene()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).capture_names().validate_scene()
    with pytest.raises(RuntimeError):
        Pipe.get(fixture()).capture_names().select_present().materialize()
