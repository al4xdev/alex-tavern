from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from ...contracts import PresetRecord


@dataclass
class Container:
    input: PresetRecord | None = None
    document: dict[str, JsonValue] | None = None
