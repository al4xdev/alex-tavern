from dataclasses import dataclass

from backend_logic.plugins.journal.contracts import PluginEvent, ReadInput


@dataclass
class Container:
    input: ReadInput | None = None
    lines: tuple[bytes, ...] | None = None
    events: tuple[PluginEvent, ...] | None = None
