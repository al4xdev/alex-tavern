from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    merged: dict[str, JsonValue] | None = None
    conflicts: dict[str, list[str]] | None = None
