from pathlib import Path

from backend_logic.plugins.boot.pointers.run import run as read_pointers
from backend_logic.plugins.catalog.plugins.run import run as read_releases
from backend_logic.plugins.store.cached.run import run as cached
from backend_logic.plugins.store.inventory.contracts import Input as InventoryInput
from backend_logic.plugins.store.inventory.run import run as inventory
from backend_logic.plugins.store.lock import STORE_LOCK

from .contracts import Input, Status


def run(initial: Input, *, data_root: Path) -> Status:
    """The Plugin Center status; the store is read under its lock as one snapshot."""
    with STORE_LOCK:
        entries = inventory(
            InventoryInput(
                installations=cached(data_root),
                pointers=read_pointers(data_root).pointers,
                releases=read_releases(initial.catalog_root),
            )
        )
    return Status(
        inventory=entries,
        loaded=initial.boot.loaded,
        disabled_for_boot=initial.boot.disabled_for_boot,
    )
