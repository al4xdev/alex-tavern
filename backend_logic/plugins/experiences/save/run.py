from pathlib import Path

from backend_logic.plugins.experiences.contracts import (
    EXPERIENCES_DIRECTORY,
    Experience,
    ExperienceError,
)
from backend_logic.plugins.experiences.parse.run import run as parse_experience
from backend_logic.plugins.store.lock import STORE_LOCK
from backend_logic.storage.files import FileStore

from .contracts import Input


def run(initial: Input, *, data_root: Path) -> Experience:
    """Store one Experience as `experiences/<id>.json` (atomic replace); ExperienceError when
    the document is invalid or names another id than the path."""
    document = initial.document
    if not isinstance(document, dict) or document.get("id") != initial.experience_id:
        raise ExperienceError("Path and Experience id must match")
    experience = parse_experience(document)
    with STORE_LOCK:
        FileStore(data_root).write_json(
            f"{EXPERIENCES_DIRECTORY}/{experience.experience_id}.json", experience.document()
        )
    return experience
