from dataclasses import dataclass

from backend_logic.storage.files import JsonValue


@dataclass(frozen=True)
class Input:
    plugin_id: str
    document: JsonValue
