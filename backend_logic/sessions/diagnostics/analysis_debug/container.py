from dataclasses import dataclass

from backend_logic.llm.evidence.journal.contracts import Page

from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    exists: bool | None = None
    page: Page | None = None
