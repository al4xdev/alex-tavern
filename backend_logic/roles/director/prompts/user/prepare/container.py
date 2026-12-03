from dataclasses import dataclass

from backend_logic.roles.director.local.window.unbounded.contracts import Window
from backend_logic.roles.director.references.capture.contracts import References

from .contracts import Input, PreparedHistory


@dataclass
class Container:
    input: Input | None = None
    references: References | None = None
    history_checked: bool = False
    owner_checked: bool = False
    window: Window | None = None
    history: PreparedHistory | None = None
    event_lines: tuple[str, ...] | None = None
    story_summary: str | None = None
    direction_lines: tuple[str, ...] | None = None
    prepared: bool = False
