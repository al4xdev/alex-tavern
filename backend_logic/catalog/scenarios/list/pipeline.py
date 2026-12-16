"""Discover mutable scenario names without opening their documents."""

from pathlib import Path
from typing import Self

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
        """Read input; set directory beneath its root. Reject escape; no filesystem I/O."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("scenario list input is required")
        relative_path = Path(relative)
        # This is lexical containment, not symlink resolution: this stage performs no I/O.
        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise ValueError("scenario directory must stay beneath the data root")
        self.container.directory = initial.data_root / relative_path
        return self

    def prepare_directory(self, *, mode: int) -> Self:
        """Require directory; create it if needed. Do not chmod existing directories."""
        directory = self.container.directory
        if directory is None:
            raise RuntimeError("scenario directory is required")
        directory.mkdir(mode=mode, parents=True, exist_ok=True)
        return self

    def read_entries(self) -> Self:
        """Require directory; read immediate entries only. Set entries; propagate I/O failure."""
        directory = self.container.directory
        if directory is None:
            raise RuntimeError("scenario directory is required")
        self.container.entries = tuple(directory.iterdir())
        return self

    def select_names(self, *, suffix: str) -> Self:
        """Require entries; set names from matching suffixes without reading documents."""
        entries = self.container.entries
        if entries is None:
            raise RuntimeError("scenario entries are required")
        # The source selects by suffix alone, including directories and dangling links.
        self.container.names = tuple(entry.stem for entry in entries if entry.suffix == suffix)
        return self

    def sort_names(self) -> Self:
        """Require names; replace names with their sorted order. No I/O."""
        names = self.container.names
        if names is None:
            raise RuntimeError("scenario names are required")
        self.container.names = tuple(sorted(names))
        return self

    def materialize(self) -> Output:
        """Require completed names, including a legitimately empty tuple; return Output."""
        names = self.container.names
        if names is None:
            raise RuntimeError("scenario names are required")
        return Output(names=names)
