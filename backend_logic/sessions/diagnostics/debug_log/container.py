from dataclasses import dataclass

from backend_logic.llm.evidence.journal.contracts import JournalLine

from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    exists: bool | None = None
    entries: tuple[JournalLine, ...] | None = None
