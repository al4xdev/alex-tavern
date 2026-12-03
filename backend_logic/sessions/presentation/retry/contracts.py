from dataclasses import dataclass

from ...state.contracts import SessionId
from ..contracts import RetainableOperation


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    operation: RetainableOperation
    operation_id: str
