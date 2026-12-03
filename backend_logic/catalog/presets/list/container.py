from dataclasses import dataclass, field
from pathlib import Path

from .contracts import Candidate
from .entry.contracts import Output as EntryOutput


@dataclass
class Container:
    input: Path | None = None
    candidates: tuple[Candidate, ...] | None = None
    entries: list[EntryOutput] = field(default_factory=list)
