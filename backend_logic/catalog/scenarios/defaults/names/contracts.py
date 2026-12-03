from dataclasses import dataclass
from pathlib import Path


@dataclass
class Input:
    assets_root: Path


@dataclass
class Output:
    names: tuple[str, ...]
