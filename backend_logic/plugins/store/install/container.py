from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.store.archive.contracts import Extracted
from backend_logic.plugins.store.contracts import Installation


@dataclass
class Container:
    input: Extracted | None = None
    destination: Path | None = None
    created: bool | None = None
    installation: Installation | None = None
    journaled: bool = False
