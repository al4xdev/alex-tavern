"""Fixed local intermediate state, also the boundary for segment fixtures."""

from dataclasses import dataclass
from pathlib import Path

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    directory: Path | None = None
    entries: tuple[Path, ...] | None = None
    names: tuple[str, ...] | None = None
