from dataclasses import dataclass, field

from backend_logic.storage.files import JsonValue

from ..contracts import SessionId


@dataclass(frozen=True)
class Input:
    document: JsonValue = field(repr=False)
    expected_identity: SessionId
