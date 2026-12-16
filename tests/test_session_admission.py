"""Domain admission of a decoded session (Source validate_game_fronts and registry checks).

Typed mutations of the finite schema36 state; the S21 observer is the Source oracle for
messages and order (spec segment21-spec.md).
"""

from collections.abc import Callable
from copy import deepcopy
from typing import Literal

import pytest
from session_state_fakes import case

from backend_logic.sessions.state.admit import run as admitting
from backend_logic.sessions.state.admit.contracts import Input
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.decode import run as decoding
from backend_logic.sessions.state.decode.contracts import Input as DecodeInput
from backend_logic.sessions.state.history import CompactionEntry
from backend_logic.sessions.state.wire.state import encode_state
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.direction.contracts import Act, Direction
from backend_logic.world.fronts.contracts import NarrativeFront, PendingDecision
from backend_logic.world.physical.contracts import (
    ActorEntity,
    PassageDimensions,
    PassageEntity,
    PhysicalValue,
)

C1 = ActorId("C1")
CLOSED: PassageDimensions = {"aperture": PhysicalValue("closed", 0, "boot", None)}


def door(
    *,
    entity_id: str = "door-1",
    key: str = "door",
    scene_key: str | None = "Harbor",
    registered_turn_number: int = 0,
    dimensions: PassageDimensions | None = None,
) -> PassageEntity:
    return PassageEntity(
        entity_id,
        key,
        scene_key,
        registered_turn_number,
        "boot",
        deepcopy(CLOSED) if dimensions is None else dimensions,
    )


def base() -> SessionState:
    state = deepcopy(case("adm", 1, "a private thought").state)
    state.durable_state.physical_entities["door-1"] = door()
    return state


def admit(state: SessionState) -> None:
    admitting.run(Input(state))


def test_the_fixture_and_its_world_admit() -> None:
    admit(base())


def put(state: SessionState, entity: PassageEntity | ActorEntity) -> None:
    state.durable_state.physical_entities[entity.entity_id] = entity


Mutation = Callable[[SessionState], None]


def _front(state: SessionState, status: Literal["active", "closed"] = "active") -> None:
    state.front_state.fronts.append(
        NarrativeFront("f1", "label", "situation", [ActorId("C2")], status, [], [])
    )


def _shadow_snapshot(state: SessionState) -> None:
    before = state.history.inputs[0].before
    before.durable_state.physical_entities["x-1"] = door(entity_id="x-1", key="x")
    before.scene.physical_facts["x"] = "y"


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda s: put(s, door(key=" ")), "key cannot be empty"),
        (lambda s: put(s, door(scene_key=None)), "requires a scene key"),
        (
            lambda s: put(
                s,
                ActorEntity(
                    "C1",
                    "ada",
                    "Harbor",
                    0,
                    "boot",
                    {"vitality": PhysicalValue("active", 0, "boot", None)},
                ),
            ),
            "position domain",
        ),
        (
            lambda s: put(
                s,
                door(
                    registered_turn_number=2,
                    dimensions={"aperture": PhysicalValue("open", 1, "u", "t")},
                ),
            ),
            "precedes entity registration",
        ),
        (
            lambda s: put(
                s, door(dimensions={"aperture": PhysicalValue("open", 0, "other", None)})
            ),
            "Untransitioned",
        ),
        (
            lambda s: put(s, door(dimensions={"aperture": PhysicalValue("open", 0, "boot", "t1")})),
            "must follow entity registration",
        ),
        (lambda s: s.durable_state.physical_entities.update({"other": door()}), "map key"),
        (lambda s: put(s, door(dimensions={})), "at least one dimension"),
        (
            lambda s: put(
                s,
                ActorEntity(
                    "C9",
                    "ghost",
                    None,
                    0,
                    "boot",
                    {"vitality": PhysicalValue("active", 0, "boot", None)},
                ),
            ),
            "lack canonical characters",
        ),
        (lambda s: s.scene.physical_facts.update({"door.aperture": "x"}), "cannot shadow"),
        (
            lambda s: setattr(s, "direction", Direction("p", [Act("a", "s", "e", 0, "")], 2, 0)),
            "Act index exceeds",
        ),
        (
            lambda s: setattr(
                s,
                "direction",
                Direction("p", [Act("a", "s", "e", 0, ""), Act("a", "t", "e", 0, "")], 0, 0),
            ),
            "duplicate global act identity",
        ),
        (_front, "narrative front assignment"),
        (
            lambda s: s.front_state.decisions.append(
                PendingDecision("d1", None, ActorId("C2"), "q", [], "pending", None, "")
            ),
            "pending decision",
        ),
        (
            lambda s: setattr(s.history.inputs[0], "automatic_compaction_checkpoint_id", "c000009"),
            "does not own its automatic",
        ),
        (_shadow_snapshot, "cannot shadow"),
    ],
)
def test_domain_refusals(mutate: Mutation, message: str) -> None:
    state = base()
    mutate(state)
    with pytest.raises(ValueError, match=message) as caught:
        admit(state)
    assert "a private thought" not in str(caught.value)


def test_duplicate_keys_partial_actor_coverage_and_closed_fronts() -> None:
    state = base()
    put(state, door(entity_id="door-2"))
    with pytest.raises(ValueError, match="key already exists"):
        admit(state)
    state = base()
    state.characters[ActorId("C2")] = deepcopy(state.characters[C1])
    state.durable_state.physical_entities["C1"] = ActorEntity(
        "C1", "ada", None, 0, "boot", {"vitality": PhysicalValue("active", 0, "boot", None)}
    )
    with pytest.raises(ValueError, match="cover every character uniformly"):
        admit(state)
    # A closed front may keep an absent participant (Source front_presence).
    state = base()
    state.characters[ActorId("C2")] = deepcopy(state.characters[C1])
    _front(state, "closed")
    admit(state)


def test_binding_to_a_manual_entry_is_refused_and_automatic_owner_admits() -> None:
    state = base()
    item = state.history.inputs[0]
    item.automatic_compaction_checkpoint_id = "c000001"
    owner = CompactionEntry("c000001", None, "manual", "t", 0, item.turn_number - 1, 1)
    state.compaction_stack = [owner]
    with pytest.raises(ValueError, match="does not own"):
        admit(state)
    state.compaction_stack = [CompactionEntry("c000001", None, "automatic", "t", 0, 0, 1)]
    admit(state)


def test_sealed_s21_acceptances_references_and_order() -> None:
    # S21 3c: entity-id spellings are not owned scene references (owned set uses keys).
    state = base()
    state.scene.physical_facts.update({"door-1": "old", "door-1.aperture": "open"})
    admit(state)
    # S21 7c: act_index may equal the number of acts (plan exhausted).
    state = base()
    state.direction = Direction("p", [Act("a", "s", "e", 0, "")], 1, 0)
    admit(state)
    # S21 6c: canonical fact references use entity ids, so a key-based one is refused.
    for reference, ok in (("door-1.aperture", True), ("door.aperture", False)):
        state = base()
        state.front_state.fronts.append(
            NarrativeFront("f1", "label", "situation", [C1], "active", [reference], [])
        )
        if ok:
            admit(state)
        else:
            with pytest.raises(ValueError):
                admit(state)
    # S21 10: scene authority is checked before front presence.
    state = base()
    state.scene.physical_facts["door"] = "shadow"
    _front(state)
    with pytest.raises(ValueError, match="cannot shadow"):
        admit(state)
    # S21 11: the registry is checked before scene authority.
    state = base()
    put(state, door(entity_id="door-2"))
    state.scene.physical_facts["door"] = "shadow"
    with pytest.raises(ValueError, match="key already exists"):
        admit(state)


def test_the_decoder_runs_admission() -> None:
    state = base()
    state.scene.physical_facts["door"] = "shadow"
    with pytest.raises(ValueError, match="cannot shadow"):
        decoding.run(DecodeInput(encode_state(state), state.session_id))
    clean = base()
    assert decoding.run(DecodeInput(encode_state(clean), clean.session_id)) == clean
