from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.store.contracts import Installation


@dataclass
class Container:
    input: Path | None = None
    directories: tuple[Path, ...] | None = None
    installations: tuple[Installation, ...] | None = None
