from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.catalog.contracts import Release


@dataclass
class Container:
    input: Path | None = None
    sources: tuple[Path, ...] | None = None
    releases: tuple[Release, ...] | None = None
