from collections.abc import Sequence
from dataclasses import dataclass

from ...characters.contracts import ActorId
from ..contracts import DurableState, PhysicalEntity, PhysicalTransition


class PhysicalTransitionRejectionError(ValueError):
    """Raised when a proposed physical transition violates provenance or state legality."""


@dataclass(frozen=True, repr=False)
class Input:
    world: DurableState
    registrations: Sequence[PhysicalEntity]
    transitions: Sequence[PhysicalTransition]
    expected_turn_number: int
    character_ids: frozenset[ActorId]
