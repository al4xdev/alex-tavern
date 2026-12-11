from typing import Literal, Self

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.direction.contracts import Direction
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.fronts.physical.validate import run as physical_evidence
from backend_logic.world.fronts.physical.validate.contracts import Input as EvidenceInput
from backend_logic.world.fronts.validate import run as front_graph
from backend_logic.world.fronts.validate.contracts import Input as GraphInput
from backend_logic.world.physical.admit import run as physical_admission
from backend_logic.world.physical.admit.contracts import Input as PhysicalInput
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.scene.contracts import Scene

from ..history import PresenceEdit
from .container import Container
from .contracts import Input


def _fact_references(world: DurableState) -> frozenset[str]:
    # Source canonical_front_fact_references: entity IDs, not public keys.
    return frozenset(
        f"{entity.entity_id}.{dimension}"
        for entity in world.physical_entities.values()
        for dimension in entity.dimensions
    )


def _scene_authority(scene: Scene, world: DurableState) -> None:
    # Exact typed references only; other dotted prose keys stay ordinary facts.
    owned = {
        reference
        for entity in world.physical_entities.values()
        for reference in [entity.key, *(f"{entity.key}.{dim}" for dim in entity.dimensions)]
    }
    if scene.physical_facts.keys() & owned:
        raise ValueError("Scene physical facts cannot shadow typed physical references")


def _direction(direction: Direction | None) -> None:
    """Source dict_to_roteiro legality beyond the shape the wire decoder admits."""
    if direction is None:
        return
    if direction.act_index < 0 or direction.act_started_tick < 0:
        raise ValueError("Invalid global act clock/index")
    if direction.act_index > len(direction.acts):
        raise ValueError("Act index exceeds the global plan")
    for act in direction.acts:
        if act.duration_ticks < 0:
            raise ValueError("Invalid act duration")
        if act.duration_ticks > 0 and not act.world_event.strip():
            raise ValueError("Positive act duration requires a concrete world event")
    identities = [act.act_id for act in direction.acts]
    if any(not identity.strip() for identity in identities) or len(set(identities)) != len(
        identities
    ):
        raise ValueError("Missing or duplicate global act identity")


def _presence(fronts: FrontState, present: set[str]) -> None:
    # Source front_presence.validate_front_presence: closed fronts may keep absentees.
    for front in fronts.fronts:
        if front.status != "closed" and not set(front.participants) <= present:
            raise ValueError("Unavailable actor retains a narrative front assignment")
    for decision in fronts.decisions:
        if decision.status == "pending" and decision.actor_id not in present:
            raise ValueError("Unavailable actor retains a pending decision")


def _fronts(
    fronts: FrontState, present: set[str], world: DurableState, cast: frozenset[ActorId]
) -> None:
    _presence(fronts, present)
    physical_evidence.run(EvidenceInput(fronts, world))
    front_graph.run(GraphInput(fronts, cast, _fact_references(world)))


def _presence_edits(
    edits: list[PresenceEdit], world: DurableState, cast: frozenset[ActorId]
) -> None:
    # Presence edits never change the entity catalog: restores need these references.
    for edit in edits:
        _fronts(edit.front_state_before, set(edit.before), world, cast)
        _fronts(edit.front_state_after, set(edit.after), world, cast)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _advance(
        self,
        required: Literal["empty", "world", "fronts", "presence"],
        reached: Literal["world", "fronts", "presence", "history"],
    ) -> Input:
        if self.container.input is None or self.container.stage != required:
            raise RuntimeError("Session admission steps must run in order")
        self.container.stage = reached
        return self.container.input

    def admit_worlds(self) -> Self:
        """Every physical registry (current and per-input snapshot), as Source decoding does."""
        state = self._advance("empty", "world").state
        cast = frozenset(state.characters)
        physical_admission.run(PhysicalInput(state.durable_state, cast))
        for item in state.history.inputs:
            physical_admission.run(PhysicalInput(item.before.durable_state, cast))
        return self

    def admit_current(self) -> Self:
        """Source validate_game_fronts order: scene authority, direction, fronts."""
        state = self._advance("world", "fronts").state
        _scene_authority(state.scene, state.durable_state)
        _direction(state.direction)
        _fronts(
            state.front_state,
            set(state.scene.present_characters),
            state.durable_state,
            frozenset(state.characters),
        )
        return self

    def admit_presence_edits(self) -> Self:
        state = self._advance("fronts", "presence").state
        _presence_edits(state.presence_edit_stack, state.durable_state, frozenset(state.characters))
        return self

    def admit_history(self) -> Self:
        """Per input: automatic binding ownership, then the snapshot's own world checks.

        One binding per whole input is structural since schema35, so the Source
        "bindings diverged" refusal cannot arise here.
        """
        state = self._advance("presence", "history").state
        cast = frozenset(state.characters)
        checkpoints = {entry.checkpoint_id: entry for entry in state.compaction_stack}
        for item in state.history.inputs:
            binding = item.automatic_compaction_checkpoint_id
            if binding is not None:
                entry = checkpoints.get(binding)
                if (
                    entry is None
                    or entry.trigger != "automatic"
                    or entry.max_turn_number + 1 != item.turn_number
                ):
                    raise ValueError(
                        "History record does not own its automatic compaction checkpoint"
                    )
            before = item.before
            _scene_authority(before.scene, before.durable_state)
            _direction(before.direction)
            _presence_edits(before.presence_edits, before.durable_state, cast)
            _fronts(
                before.front_state,
                set(before.scene.present_characters),
                before.durable_state,
                cast,
            )
        return self

    def materialize(self) -> None:
        if self.container.stage != "history":
            raise RuntimeError("Session admission has not completed")
