from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId

from ...state.contracts import SessionId
from ..contracts import RetainableOperation, RetainablePayload


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    operation: RetainableOperation
    operation_id: str
    revision: int
    viewer_id: ActorId
    payload: RetainablePayload
