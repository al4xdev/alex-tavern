from dataclasses import dataclass

from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.catalog.contracts import Release
from backend_logic.plugins.store.contracts import Installation


@dataclass(frozen=True)
class Input:
    """A consistent snapshot: cached installations, valid active pointers, catalog releases."""

    installations: tuple[Installation, ...]
    pointers: tuple[ActivePointer, ...]
    releases: tuple[Release, ...]
