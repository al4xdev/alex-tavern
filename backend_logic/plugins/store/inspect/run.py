import tempfile
from pathlib import Path

from backend_logic.plugins.store.archive.contracts import Input as ArchiveInput
from backend_logic.plugins.store.archive.run import run as extract

from .contracts import Inspected


def run(initial: Path) -> Inspected:
    """Review a plugin ZIP (absolute path) without installing it; StoreError when refused."""
    with tempfile.TemporaryDirectory(prefix="alex-tavern-plugin-inspect-") as scratch:
        extracted = extract(ArchiveInput(archive=initial, scratch=Path(scratch)))
        return Inspected(manifest=extracted.package.manifest, sha256=extracted.sha256)
