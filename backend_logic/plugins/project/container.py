from dataclasses import dataclass, field
from pathlib import Path

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    prepared: bool = False
    copied: bool = False
    overlaid: bool = False
    generated: list[Path] = field(default_factory=list)
    composed: bool = False
