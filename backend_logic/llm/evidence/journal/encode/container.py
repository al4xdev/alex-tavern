from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from .contracts import EncodedLine, Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    document: dict[str, JsonValue] | None = None
    line: EncodedLine | None = None
