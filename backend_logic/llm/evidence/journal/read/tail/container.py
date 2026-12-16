from dataclasses import dataclass

from ...contracts import JournalLine
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    relative: str | None = None
    window: tuple[bytes, ...] | None = None
    entries: tuple[JournalLine, ...] | None = None
