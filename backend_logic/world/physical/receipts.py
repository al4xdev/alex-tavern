"""Occurrence evidence, not a transition proposal or a read of current physical state."""

from dataclasses import dataclass
from typing import Literal

from .contracts import PhysicalDimension, PhysicalKind, PhysicalState


@dataclass(frozen=True)
class PhysicalReceipt:
    # Admission must relate kind/dimension/states and registration/transition identities.
    change_kind: Literal["registration", "transition"]
    entity_id: str
    key: str
    kind: PhysicalKind
    dimension: PhysicalDimension
    from_state: PhysicalState | None
    to_state: PhysicalState
    update_id: str
    transition_id: str | None
    turn_number: int


@dataclass(frozen=True)
class PhysicalCondition:
    entity_key: str
    dimension: PhysicalDimension
    state: PhysicalState
    mode: Literal["current", "attained"]
