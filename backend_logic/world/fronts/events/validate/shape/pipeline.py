from typing import Self

from backend_logic.world.physical.receipts import PhysicalReceipt
from backend_logic.world.physical.vocabulary import DIMENSIONS, STATES

from ....contracts import FrontEvent
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: FrontEvent) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate(self) -> Self:
        """Exact occurrence shape only; receipt legality follows in its owning parent.

        State strings intentionally precede vocabulary/edge checks, as in Source.
        No coercion, graph links, positivity checks or mutation.
        """
        if self.container.input is None:
            raise RuntimeError("Occurrence shape validation requires input")
        event = self.container.input
        if type(event) is not FrontEvent:
            raise ValueError("Invalid event object")
        if type(event.event_id) is not str:
            raise ValueError("Invalid type for event.event_id")
        if event.origin_front_id is not None and type(event.origin_front_id) is not str:
            raise ValueError("Invalid type for event.origin_front_id")
        if type(event.affected_front_ids) is not list or any(
            type(identity) is not str for identity in event.affected_front_ids
        ):
            raise ValueError("Invalid event.affected_front_ids")
        if type(event.event_kind) is not str or event.event_kind not in (
            "observation",
            "audible_speech",
            "identity_claim",
            "physical_outcome",
            "scene_change",
        ):
            raise ValueError("Invalid event.event_kind")
        if type(event.physical_changes) is not list:
            raise ValueError("event.physical_changes must be an array")
        for receipt in event.physical_changes:
            if type(receipt) is not PhysicalReceipt:
                raise ValueError("Invalid physical receipt object")
            if type(receipt.change_kind) is not str or receipt.change_kind not in (
                "registration",
                "transition",
            ):
                raise ValueError("Invalid physical receipt change_kind")
            if type(receipt.entity_id) is not str:
                raise ValueError("Invalid type for physical receipt entity_id")
            if type(receipt.key) is not str:
                raise ValueError("Invalid type for physical receipt key")
            if type(receipt.kind) is not str or receipt.kind not in DIMENSIONS:
                raise ValueError("Invalid physical receipt kind")
            if type(receipt.dimension) is not str or receipt.dimension not in STATES:
                raise ValueError("Invalid physical receipt dimension")
            if receipt.from_state is not None and type(receipt.from_state) is not str:
                raise ValueError("Invalid type for physical receipt from_state")
            if type(receipt.to_state) is not str:
                raise ValueError("Invalid type for physical receipt to_state")
            if type(receipt.update_id) is not str:
                raise ValueError("Invalid type for physical receipt update_id")
            if receipt.transition_id is not None and type(receipt.transition_id) is not str:
                raise ValueError("Invalid type for physical receipt transition_id")
            if type(receipt.turn_number) is not int:
                raise ValueError("Invalid type for physical receipt turn_number")
        if type(event.content) is not str:
            raise ValueError("Invalid type for event.content")
        if type(event.public_reference) is not str:
            raise ValueError("Invalid type for event.public_reference")
        if type(event.witness_ids) is not list or any(
            type(identity) is not str for identity in event.witness_ids
        ):
            raise ValueError("Invalid event.witness_ids")
        if type(event.delivered_front_ids) is not list or any(
            type(identity) is not str for identity in event.delivered_front_ids
        ):
            raise ValueError("Invalid event.delivered_front_ids")
        if type(event.turn_number) is not int:
            raise ValueError("Invalid type for event.turn_number")
        self.container.checked = True
        return self

    def materialize(self) -> None:
        if self.container.input is None or not self.container.checked:
            raise RuntimeError("Occurrence shape validation has not completed")
