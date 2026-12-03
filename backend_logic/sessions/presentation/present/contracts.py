from dataclasses import dataclass

from ...state.contracts import SessionState
from ..contracts import RetainableOperation, RetainablePayload


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    operation: RetainableOperation
    payload: RetainablePayload
    retain: bool
    operation_id: str | None = None
