from dataclasses import dataclass

from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.catalog.contracts import Release
from backend_logic.plugins.experiences.contracts import Experience
from backend_logic.plugins.store.contracts import Applied, Change, Installation, Installed

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    experience: Experience | None = None
    releases: tuple[Release, ...] | None = None
    installed: tuple[Installed, ...] | None = None
    # Every cached installation once resolution ends, including the ones it installed.
    installations: tuple[Installation, ...] | None = None
    # The installation each Experience plugin resolves to, in Experience order.
    targets: tuple[Installation, ...] | None = None
    pointers: tuple[ActivePointer, ...] | None = None
    change: Change | None = None
    applied: Applied | None = None
