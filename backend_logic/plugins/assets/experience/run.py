from pathlib import Path

from backend_logic.plugins.assets.confine import confined_file
from backend_logic.plugins.experiences.contracts import EXPERIENCE_ASSETS_DIRECTORY
from backend_logic.storage.files import FileStore


def run(initial: str, *, data_root: Path) -> Path | None:
    """A file under `<data root>/experiences/assets/` named by the request path, or None."""
    return confined_file(FileStore(data_root).path(EXPERIENCE_ASSETS_DIRECTORY), initial)
