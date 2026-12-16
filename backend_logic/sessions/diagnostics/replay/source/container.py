from dataclasses import dataclass

from backend_logic.llm.evidence.journal.contracts import JournalLine
from backend_logic.storage.files import JsonValue

from .contracts import Input, Source


@dataclass(repr=False)
class Container:
    input: Input | None = None
    # Selected selector fields + unadmitted request object, before typed decoding.
    agent: str | None = None
    turn_number: int | None = None
    request: JsonValue = None
    candidates: tuple[JournalLine, ...] | None = None
    source: Source | None = None
