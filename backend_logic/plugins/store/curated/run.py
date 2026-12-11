from pathlib import Path

from backend_logic.plugins.store.contracts import Installed
from backend_logic.plugins.store.lock import STORE_LOCK

from .contracts import Input
from .pipeline import Pipe


def run(initial: Input, *, data_root: Path, catalog_root: Path) -> Installed:
    """Install a bundled release into the cache, keyed by its deterministic pack digest."""
    with STORE_LOCK:
        # fmt: off
        return (
            Pipe.get(initial)
                .read_catalog(catalog_root=catalog_root)
                    .select_release()
                        .pack_release()
                            .install(data_root=data_root)
            .materialize()
        )
        # fmt: on
