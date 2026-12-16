from dataclasses import dataclass

from backend_logic.plugins.boot.blame.contracts import BlameRecord

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    previous: BlameRecord | None = None
    previous_read: bool = False
    record: BlameRecord | None = None
    written: bool = False
