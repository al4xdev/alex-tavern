"""The curated Experiences of the bundled catalog and their image assets."""

import os
from pathlib import Path, PurePosixPath
from typing import Self

from backend_logic.plugins.catalog.contracts import EXPERIENCES_SOURCE, BundledExperience
from backend_logic.plugins.experiences.contracts import ExperienceError
from backend_logic.plugins.experiences.parse.run import run as parse_experience
from backend_logic.storage.files import FileStore

from .container import Container


def _image(directory: Path, image: str) -> Path | None:
    """Bundled images are `assets/<file>` beside the documents; anything else is invalid."""
    if not image:
        return None
    path = PurePosixPath(image)
    if len(path.parts) != 2 or path.parts[0] != "assets" or path.name.startswith("."):
        raise ExperienceError(f"bundled image {image!r} must be assets/<file>")
    source = directory / "assets" / path.name
    if source.is_symlink() or not source.is_file():
        raise ExperienceError(f"bundled image {image!r} is missing")
    return source


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Path) -> Self:
        if not initial.is_absolute():
            raise ValueError("the catalog root must be absolute")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _directory(self) -> Path:
        if self.container.input is None:
            raise RuntimeError("the catalog root is required")
        return self.container.input / EXPERIENCES_SOURCE

    def list_documents(self) -> Self:
        try:
            with os.scandir(self._directory()) as iterator:
                names = sorted(
                    entry.name
                    for entry in iterator
                    if entry.name.endswith(".json") and entry.is_file(follow_symlinks=False)
                )
        except FileNotFoundError:
            names = []
        self.container.documents = tuple(names)
        return self

    def decode_documents(self) -> Self:
        """Invalid curated Experiences are left out, as invalid plugin sources are."""
        documents = self.container.documents
        if documents is None:
            raise RuntimeError("decoding requires the listed documents")
        directory = self._directory()
        experiences: list[BundledExperience] = []
        for name in documents:
            try:
                experience = parse_experience(FileStore(directory).read_json(name))
                image = _image(directory, experience.image)
            except ExperienceError, OSError, ValueError:
                continue
            experiences.append(BundledExperience(experience, f"{EXPERIENCES_SOURCE}/{name}", image))
        self.container.experiences = tuple(experiences)
        return self

    def materialize(self) -> tuple[BundledExperience, ...]:
        if self.container.experiences is None:
            raise RuntimeError("catalog reading is incomplete")
        return self.container.experiences
