from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.space.host import SpaceHost


@dataclass(frozen=True)
class Input:
    """Absolute, existing data root and the bundled catalog root (it may be missing)."""

    data_root: Path
    catalog_root: Path


@dataclass(frozen=True, repr=False)
class Resources:
    """`spaces` is the host plugin code will use, so config writes share its locks."""

    spaces: SpaceHost
    environment: WheelInstaller
