from dataclasses import dataclass

from backend_logic.plugins.journal.contracts import AppendInput, PluginEvent
from backend_logic.storage.files import JsonValue


@dataclass
class Container:
    input: AppendInput | None = None
    details: dict[str, JsonValue] | None = None
    event: PluginEvent | None = None
    line: bytes | None = None
    appended: bool = False
