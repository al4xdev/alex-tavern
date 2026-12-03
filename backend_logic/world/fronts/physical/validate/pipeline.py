from typing import Self

from backend_logic.world.physical.vocabulary import STATES

from .container import Container
from .contracts import Input
from .occurrence import run as validating
from .occurrence.contracts import Input as OccurrenceInput


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate_occurrences(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Physical evidence requires fronts and canonical world")
        for event in self.container.input.fronts.events:
            validating.run(OccurrenceInput(event, self.container.input.world))
        self.container.occurrences_checked = True
        return self

    def confirm_conditions(self) -> Self:
        """Require checked occurrences/bindings; source front_physical_conditions29–48/80–118.

        Planned/attained conditions unique; attained subset planned and mode attained.
        Every planned key/dimension/state registered and legal, mode current/attained.
        Every attained condition needs an event in beat.evidence_event_ids affecting
        its owning front: physical_outcome + transition receipt matching key/dimension/
        target and the same registered entity identity. Registration, current value
        or prose NEVER proves historical attainment. Later reclosure does not erase
        prior opening. No completing beats or world mutation; set conditions_checked.
        """
        if self.container.input is None or not self.container.occurrences_checked:
            raise RuntimeError("Physical conditions require checked canonical occurrences")
        fronts = self.container.input.fronts
        world = self.container.input.world
        entities = {entity.key: entity for entity in world.physical_entities.values()}
        for front in fronts.fronts:
            for beat in front.beats:
                if len(beat.physical_conditions) != len(set(beat.physical_conditions)):
                    raise ValueError("Duplicate physical condition")
                if len(beat.attained_conditions) != len(set(beat.attained_conditions)):
                    raise ValueError("Duplicate historical attainment")
                if not set(beat.attained_conditions) <= set(beat.physical_conditions):
                    raise ValueError("Attainment must reference a planned condition")
                if any(goal.mode != "attained" for goal in beat.attained_conditions):
                    raise ValueError("Current conditions cannot be historical attainment")
                for goal in beat.physical_conditions:
                    if goal.mode not in ("current", "attained"):
                        raise ValueError("Invalid physical condition mode")
                    entity = entities.get(goal.entity_key)
                    if entity is None:
                        raise ValueError("Physical condition references an unregistered entity")
                    if (
                        goal.dimension not in entity.dimensions
                        or goal.state not in STATES[goal.dimension]
                    ):
                        raise ValueError("Physical condition references an invalid dimension/state")
                for goal in beat.attained_conditions:
                    proved = False
                    for event in fronts.events:
                        if (
                            event.event_id not in beat.evidence_event_ids
                            or front.front_id not in event.affected_front_ids
                            or event.event_kind != "physical_outcome"
                        ):
                            continue
                        for receipt in event.physical_changes:
                            registered = world.physical_entities.get(receipt.entity_id)
                            if (
                                receipt.change_kind == "transition"
                                and receipt.key == goal.entity_key
                                and receipt.dimension == goal.dimension
                                and receipt.to_state == goal.state
                                and registered is not None
                                and registered.key == receipt.key
                                and registered.kind == receipt.kind
                                and receipt.dimension in registered.dimensions
                            ):
                                proved = True
                                break
                        if proved:
                            break
                    if not proved:
                        raise ValueError(
                            "Historical physical attainment requires its transition receipt"
                        )
        self.container.conditions_checked = True
        return self

    def materialize(self) -> None:
        if not self.container.occurrences_checked or not self.container.conditions_checked:
            raise RuntimeError("Canonical physical evidence validation has not completed")
