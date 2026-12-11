from dataclasses import replace
from pathlib import Path

from backend_logic.plugins.catalog.experiences.run import run as read_bundled
from backend_logic.plugins.experiences.contracts import (
    EXPERIENCE_ASSETS_DIRECTORY,
    EXPERIENCES_DIRECTORY,
    ExperienceId,
)
from backend_logic.plugins.store.lock import STORE_LOCK
from backend_logic.storage.files import FileStore, JsonValue


def _read(store: FileStore, relative: str) -> bytes | None:
    try:
        return store.read_bytes(relative)
    except FileNotFoundError:
        return None


def run(initial: Path, *, data_root: Path) -> tuple[ExperienceId, ...]:
    """Materialize the bundled catalog's Experiences under the data root (original hub sync).

    Each curated Experience is written to `experiences/<id>.json` with its image copied to
    `experiences/assets/<file>` and referenced as `/experiences/assets/<file>`. Files already
    holding the same content are not rewritten. Curated ids overwrite stored ones; other
    stored Experiences are untouched. Returns the curated ids.
    """
    store = FileStore(data_root)
    with STORE_LOCK:
        synced: list[ExperienceId] = []
        for bundled in read_bundled(initial):
            experience = bundled.experience
            image = ""
            if bundled.image is not None:
                relative = f"{EXPERIENCE_ASSETS_DIRECTORY}/{bundled.image.name}"
                payload = bundled.image.read_bytes()
                if _read(store, relative) != payload:
                    store.write_bytes(relative, payload)
                image = f"/{relative}"
            document = replace(experience, image=image).document()
            path = f"{EXPERIENCES_DIRECTORY}/{experience.experience_id}.json"
            try:
                current: JsonValue = store.read_json(path)
            except FileNotFoundError, ValueError:
                current = None
            if current != document:
                store.write_json(path, document)
            synced.append(experience.experience_id)
        return tuple(synced)
