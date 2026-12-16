from typing import Self

from backend_logic.world.physical.vocabulary import DIMENSIONS, STATES, TRANSITIONS

from .container import Container
from .contracts import Input
from .shape import run as shaping


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate_shape(self) -> Self:
        """Require input; delegate exact shape shared with whole-graph admission."""
        if self.container.input is None:
            raise RuntimeError("Occurrence shape validation requires input")
        shaping.run(self.container.input.event)
        self.container.shape_checked = True
        return self

    def validate_receipts(self) -> Self:
        """Require checked shape; validate source narrative_fronts180–204.

        Id/key/update nonblank; positive receipt turn equals event turn; unique
        (entity_id,dimension) per event; legal kind/dimension/target state. Registration
        has no from_state or transition_id. Transition needs physical_outcome,
        nonblank transition_id and an allowed edge (durable_state20–80). Empty
        receipts are valid, including event turn0; negative EVENT turns are the
        outer front-counter owner's check, not silently added here. No world lookup,
        prose inference or mutation. ValueError on refusal; set receipts_checked.
        """
        if self.container.input is None or not self.container.shape_checked:
            raise RuntimeError("Receipt validation requires checked occurrence shape")
        event = self.container.input.event
        writes: set[tuple[str, str]] = set()
        for receipt in event.physical_changes:
            if any(
                not value.strip() for value in (receipt.entity_id, receipt.key, receipt.update_id)
            ):
                raise ValueError("Physical receipt requires nonblank identities")
            if receipt.turn_number < 1 or receipt.turn_number != event.turn_number:
                raise ValueError("Physical receipt must belong to its positive event turn")
            write = (receipt.entity_id, receipt.dimension)
            if write in writes:
                raise ValueError("Duplicate physical write in one event")
            writes.add(write)
            if receipt.dimension not in DIMENSIONS[receipt.kind]:
                raise ValueError("Physical receipt dimension is not allowed for its kind")
            if receipt.to_state not in STATES[receipt.dimension]:
                raise ValueError("Invalid physical receipt target state")
            if receipt.change_kind == "registration":
                if receipt.from_state is not None or receipt.transition_id is not None:
                    raise ValueError("Registration receipt cannot declare a transition")
            elif (
                event.event_kind != "physical_outcome"
                or receipt.transition_id is None
                or not receipt.transition_id.strip()
                or (receipt.from_state, receipt.to_state) not in TRANSITIONS[receipt.dimension]
            ):
                raise ValueError("Transition receipt requires an actual legal physical outcome")
        self.container.receipts_checked = True
        return self

    def materialize(self) -> None:
        if not self.container.shape_checked or not self.container.receipts_checked:
            raise RuntimeError("Occurrence receipt validation has not completed")
