"""Read-only builtin discovery; unlike mutable listing it never creates directories."""

from pathlib import Path
from typing import Self

from backend_logic.storage.paths import UnsafePathError, confined_path

from .container import Container
from .contracts import Input, Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def resolve_directory(self, *, relative: str) -> Self:
        """Require input; set a confined directory beneath the supplied asset root; no I/O."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("resolve_directory requires input")
        if (
            not relative
            or Path(relative).is_absolute()
            or any(part in {"", ".", ".."} for part in relative.split("/"))
            or any(character in relative for character in ("\\", "\0", ":"))
        ):
            raise UnsafePathError("Builtin directory must be a confined relative path")
        # Lexical preparation performs no I/O; filesystem confinement is checked at read.
        self.container.directory = initial.assets_root / relative
        return self

    def read_entries(self) -> Self:
        """Require directory; set immediate entries without creating/changing any directory."""
        directory = self.container.directory
        if directory is None:
            raise RuntimeError("read_entries requires a directory")
        directory = confined_path(directory.parent, directory.name)
        self.container.entries = tuple(directory.iterdir())
        return self

    def select_names(self, *, suffix: str) -> Self:
        """Require entries; set names from matching suffixes, without reading contents."""
        entries = self.container.entries
        if entries is None:
            raise RuntimeError("select_names requires entries")
        # The source selects suffixes only: directories and dangling links also qualify.
        self.container.names = tuple(entry.stem for entry in entries if entry.suffix == suffix)
        return self

    def sort_names(self) -> Self:
        """Require names; replace with sorted names; never infer a selected scenario here."""
        names = self.container.names
        if names is None:
            raise RuntimeError("sort_names requires names")
        self.container.names = tuple(sorted(names))
        return self

    def materialize(self) -> Output:
        """Require completed names; an empty tuple is valid discovery, not a chosen default."""
        names = self.container.names
        if names is None:
            raise RuntimeError("materialize requires names")
        return Output(names=names)
