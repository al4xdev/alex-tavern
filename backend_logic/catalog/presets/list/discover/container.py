from dataclasses import dataclass
from pathlib import Path

from ..contracts import Candidate
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    user_directory: Path | None = None
    builtin_entries: tuple[Path, ...] | None = None
    user_entries: tuple[Path, ...] | None = None
    candidates: tuple[Candidate, ...] | None = None
