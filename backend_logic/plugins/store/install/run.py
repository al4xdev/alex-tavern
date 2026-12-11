import tempfile
from pathlib import Path

from backend_logic.plugins.store.archive.contracts import Input as ArchiveInput
from backend_logic.plugins.store.archive.run import run as extract
from backend_logic.plugins.store.contracts import Installed
from backend_logic.plugins.store.lock import STORE_LOCK

from .pipeline import Pipe


def run(initial: Path, *, data_root: Path) -> Installed:
    """Install the plugin ZIP `initial` (absolute) into the cache; idempotent per archive.

    Installing never activates. Raises StoreError when the archive or package is refused.
    """
    with STORE_LOCK, tempfile.TemporaryDirectory(prefix="alex-tavern-plugin-") as scratch:
        extracted = extract(ArchiveInput(archive=initial, scratch=Path(scratch)))
        # fmt: off
        return (
            Pipe.get(extracted)
                .locate(data_root=data_root)
                    .publish()
                        .admit_destination()
                .journal(data_root=data_root)
            .materialize()
        )
        # fmt: on
