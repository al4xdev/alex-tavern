from dataclasses import dataclass

from backend_logic.roles.director.local.capture.contracts import CapturedHistoryRow, LocalContext


@dataclass
class Container:
    input: LocalContext | None = None
    history: list[CapturedHistoryRow] | None = None
    event_lines: tuple[str, ...] | None = None
