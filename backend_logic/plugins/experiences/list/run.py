import os
from pathlib import Path

from backend_logic.plugins.experiences.contracts import (
    EXPERIENCES_DIRECTORY,
    Experience,
    ExperienceError,
)
from backend_logic.plugins.experiences.parse.run import run as parse_experience
from backend_logic.plugins.store.lock import STORE_LOCK
from backend_logic.storage.files import FileStore


def run(initial: Path) -> tuple[Experience, ...]:
    """Stored Experiences under the absolute data root, by file name; unreadable or invalid
    documents are left out, as in the original listing."""
    store = FileStore(initial)
    with STORE_LOCK:
        try:
            with os.scandir(store.path(EXPERIENCES_DIRECTORY)) as iterator:
                names = sorted(
                    entry.name
                    for entry in iterator
                    if entry.name.endswith(".json") and entry.is_file(follow_symlinks=False)
                )
        except FileNotFoundError:
            return ()
        experiences: list[Experience] = []
        for name in names:
            try:
                experiences.append(
                    parse_experience(store.read_json(f"{EXPERIENCES_DIRECTORY}/{name}"))
                )
            except ExperienceError, OSError, ValueError:
                continue
        return tuple(experiences)
