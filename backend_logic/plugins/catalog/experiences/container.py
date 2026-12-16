from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.catalog.contracts import BundledExperience


@dataclass
class Container:
    input: Path | None = None
    documents: tuple[str, ...] | None = None
    experiences: tuple[BundledExperience, ...] | None = None
