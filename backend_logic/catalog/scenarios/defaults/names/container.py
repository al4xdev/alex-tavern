from dataclasses import dataclass
from pathlib import Path

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    directory: Path | None = None
    entries: tuple[Path, ...] | None = None
    names: tuple[str, ...] | None = None
