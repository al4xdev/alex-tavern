from dataclasses import dataclass
from typing import Literal

from .contracts import HistoryEntry, Input


@dataclass
class Container:
    input: Input | None = None
    entries: tuple[HistoryEntry, ...] | None = None
    lines: list[str] | None = None
    stage: Literal["empty", "copied", "history", "events"] = "empty"
