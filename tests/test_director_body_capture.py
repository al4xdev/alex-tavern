"""Present-body projection uses actual References; malformed cases are diagnostics."""

from copy import deepcopy
from typing import Literal

import pytest
from physical_capture_fakes import physical_state

from backend_logic.roles.director.bodies.capture.contracts import CapturedBody, Input
from backend_logic.roles.director.bodies.capture.pipeline import Pipe
from backend_logic.roles.director.bodies.capture.run import run
from backend_logic.world.characters.contracts import ActorId


@pytest.mark.parametrize("presence", ("both", "only-second", "empty"))
def test_present_cast_order_public_mind_names_and_detached_bodies(
    presence: Literal["both", "only-second", "empty"],
) -> None:
    state = physical_state("enriched-focused-A")
    state.characters[ActorId("C1")].mind.name = " Ada "
    state.characters[ActorId("C2")].mind.name = "ada"
    # Presence order must not replace cast order. Front focus is not a body input.
    state.scene.present_characters = (
        [ActorId("C2"), ActorId("C1")]
        if presence == "both"
        else [ActorId("C2")]
        if presence == "only-second"
        else []
    )
    state.scene.positions = {
        identity: position
        for identity, position in state.scene.positions.items()
        if identity in state.scene.present_characters
    }
    before = deepcopy(state)
    pipe = Pipe.get(Input(state.characters, state.scene)).capture_references()
    references = pipe.container.references
    assert references is not None
    result = pipe.capture_bodies().materialize()
    assert pipe.container.references is references
    assert result is pipe.container.bodies
    ada = CapturedBody(ActorId("C1"), " Ada ", "synthetic blue coat", "synthetic appearance")
    bo = CapturedBody(ActorId("C2"), "ada", "synthetic red scarf", "synthetic appearance")
    expected = (ada, bo) if presence == "both" else (bo,) if presence == "only-second" else ()
    assert result == expected
    assert state == before
    state.characters[ActorId("C2")].body.physical_description = "changed later"
    state.characters[ActorId("C2")].body.outfit = "changed later"
    state.characters[ActorId("C2")].mind.name = "changed later"
    assert result == expected


@pytest.mark.parametrize("name", ("Player", "Narrator", "\t ", "Synthetic Ada"))
def test_invalid_name_diagnostics_outside_admission_preconditions(name: str) -> None:
    state = physical_state("enriched-no-front")
    state.characters[ActorId("C2")].mind.name = name
    # Absent cast members still undergo References validation.
    with pytest.raises(ValueError, match="Missing, ambiguous or reserved"):
        run(Input(state.characters, state.scene))


def test_unknown_scene_diagnostic_outside_admission_preconditions() -> None:
    state = physical_state("no-front")
    state.scene.present_characters.append(ActorId("unknown"))
    with pytest.raises(ValueError, match="Unknown canonical actor reference"):
        run(Input(state.characters, state.scene))


def test_body_leaf_requires_actual_reference_stage() -> None:
    state = physical_state("no-front")
    with pytest.raises(RuntimeError, match="requires input and references"):
        Pipe.get(Input(state.characters, state.scene)).capture_bodies()
