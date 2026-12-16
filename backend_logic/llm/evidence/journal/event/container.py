from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from ..encode.contracts import EncodedLine
from .contracts import Event, Receipt


@dataclass(repr=False)
class Container:
    input: Event | None = None
    relative: str | None = None
    document: dict[str, JsonValue] | None = None
    line: EncodedLine | None = None
    receipt: Receipt | None = None
