from dataclasses import dataclass
from pathlib import Path

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    destination: Path | None = None
    checked: bool = False
    removed: bool = False
    journaled: bool = False
