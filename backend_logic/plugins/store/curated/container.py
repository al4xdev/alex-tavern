from dataclasses import dataclass

from backend_logic.plugins.catalog.contracts import Release
from backend_logic.plugins.store.contracts import Installed

from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    releases: tuple[Release, ...] | None = None
    release: Release | None = None
    archive: bytes | None = None
    installed: Installed | None = None
