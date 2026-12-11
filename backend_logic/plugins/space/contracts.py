from dataclasses import dataclass
from pathlib import Path


class SpaceNotConfiguredError(RuntimeError):
    """No boot configured plugin spaces in this process (or it chose another data root)."""


@dataclass(frozen=True)
class SpaceSetup:
    """The absolute data root holding `plugins/config/`, `plugins/storage/` and the journal."""

    data_root: Path
