from pathlib import Path
from typing import Self

from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import PresetSummary
from .container import Container
from .contracts import Candidate
from .discover import run as discovering
from .discover.contracts import Input as DiscoverInput
from .entry import run as reading_entry


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Path) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def discover(self, *, assets_root: Path) -> Self:
        if self.container.input is None:
            raise RuntimeError("preset discovery requires user root")
        self.container.candidates = discovering.run(
            DiscoverInput(self.container.input, assets_root)
        )
        return self

    async def read_entry(
        self, candidate: Candidate, *, store: FileStore, assets: FileStore, locks: LockRegistry
    ) -> Self:
        """Integrate one child output; never resolve user-over-builtin precedence here."""
        self.container.entries.append(
            await reading_entry.run(candidate, store=store, assets=assets, locks=locks)
        )
        return self

    def materialize(self) -> tuple[PresetSummary, ...]:
        """Require all candidates consumed; omit only completed absent entries.

        Preserve source order and duplicate names; never globally sort/deduplicate,
        swallow corrupt-record errors or include raw avatar/character data.
        """
        if self.container.candidates is None:
            raise RuntimeError("preset listing requires completed discovery")
        if len(self.container.entries) != len(self.container.candidates):
            raise RuntimeError("preset listing requires all candidate entries completed")
        return tuple(entry.summary for entry in self.container.entries if entry.summary is not None)
