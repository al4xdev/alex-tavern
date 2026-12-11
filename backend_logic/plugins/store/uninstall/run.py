from pathlib import Path

from backend_logic.plugins.store.lock import STORE_LOCK

from .contracts import Input, Uninstalled
from .pipeline import Pipe


def run(initial: Input, *, data_root: Path) -> Uninstalled:
    """Delete one cached package; StoreError when it is missing, invalid, active or loaded."""
    with STORE_LOCK:
        # fmt: off
        return (
            Pipe.get(initial)
                .locate(data_root=data_root)
                    .check_package()
                        .refuse_in_use(data_root=data_root)
                            .remove()
                .journal(data_root=data_root)
            .materialize()
        )
        # fmt: on
