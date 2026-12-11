from dataclasses import dataclass

from backend_logic.storage.files import JsonValue


@dataclass(frozen=True)
class Input:
    """A PUT: the raw document and the id named by the request path."""

    experience_id: str
    document: JsonValue
