"""Builtin defaults composition. No mutable-scenario fallback or user-directory creation."""

from pathlib import Path
from typing import Self

from backend_logic.storage.files import FileStore

from ..builtin.read import run as reading
from ..builtin.read.contracts import Input as ReadInput
from .container import Container
from .contracts import Input, Output
from .names import run as listing
from .names.contracts import Input as NamesInput


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def list_names(self, *, assets_root: Path) -> Self:
        """Set available through the names child; resources come from the initial owner."""
        self.container.available = listing.run(NamesInput(assets_root=assets_root)).names
        return self

    def select_name(self, *, preferred: str | None) -> Self:
        """Require available; set selected_name from preference or first sorted builtin.

        An absent/empty preference follows the existing default-selection contract.
        Forward an explicit name even when absent from discovery; the reader decides
        whether its file exists. Discovery is not an authority over later reads.
        No available implicit default raises rather than fabricating a definition.
        """
        if self.container.available is None:
            raise RuntimeError("select_name requires available builtin names")
        selected_name = preferred
        if not selected_name:
            selected_name = self.container.available[0] if self.container.available else ""
        if not selected_name:
            raise LookupError("No default scenario available.")
        self.container.selected_name = selected_name
        return self

    def read_selected(self, *, assets: FileStore) -> Self:
        """Require selected_name; invoke the builtin reader and set definition."""
        if self.container.selected_name is None:
            raise RuntimeError("read_selected requires a selected builtin name")
        result = reading.run(ReadInput(name=self.container.selected_name), assets=assets)
        self.container.definition = result.definition
        return self

    def materialize(self) -> Output:
        """Require available/selected_name/definition; retain provenance for the caller."""
        if self.container.available is None:
            raise RuntimeError("materialize requires available builtin names")
        if self.container.selected_name is None:
            raise RuntimeError("materialize requires a selected builtin name")
        if self.container.definition is None:
            raise RuntimeError("materialize requires a read builtin definition")
        return Output(
            available=self.container.available,
            selected_name=self.container.selected_name,
            definition=self.container.definition,
        )
