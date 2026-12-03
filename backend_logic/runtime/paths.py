"""Runtime-owned roots, supplied explicitly by application composition.

No environment variables, CWD defaults, directory creation or state loading.
Root validation precedes any resolution of symlinks: links are rejected, not
silently followed. Values are absolute and stay independent of future CWD/env
changes. Configuration decides the paths once; consumers share this value.
"""

from dataclasses import dataclass
from pathlib import Path

from backend_logic.storage.paths import absolute_root


@dataclass(frozen=True)
class RuntimePaths:
    data_root: Path
    assets_root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "data_root", absolute_root(self.data_root))
        object.__setattr__(self, "assets_root", absolute_root(self.assets_root))
