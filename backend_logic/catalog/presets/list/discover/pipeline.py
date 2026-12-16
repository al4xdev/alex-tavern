from typing import Self

from ..contracts import Candidate
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def prepare_user_directory(self, *, directory: str, mode: int) -> Self:
        """Require input; prepare only user_root/directory and set user_directory.

        Idempotent mkdir for the mutable catalog; never create/change builtin assets.
        No record reads or name normalization yet.
        """
        if self.container.input is None:
            raise RuntimeError("directory preparation requires discovery input")
        user_directory = self.container.input.user_root / directory
        user_directory.mkdir(mode=mode, parents=True, exist_ok=True)
        self.container.user_directory = user_directory
        return self

    def read_builtin_entries(self, *, directory: str, pattern: str) -> Self:
        """Require input; glob assets_root/directory into builtin_entries, including empty."""
        if self.container.input is None:
            raise RuntimeError("builtin discovery requires input")
        directory_path = self.container.input.assets_root / directory
        self.container.builtin_entries = tuple(directory_path.glob(pattern))
        return self

    def read_user_entries(self, *, pattern: str) -> Self:
        """Require user_directory; glob into user_entries, including empty."""
        if self.container.user_directory is None:
            raise RuntimeError("user discovery requires prepared directory")
        self.container.user_entries = tuple(self.container.user_directory.glob(pattern))
        return self

    def order_sources(self) -> Self:
        """Require both completed discoveries; sort paths within each source.

        Set candidates to builtin stems followed by user stems. Preserve homonyms
        and origin; filename admission happens in the entry child before its lock.
        """
        if self.container.builtin_entries is None or self.container.user_entries is None:
            raise RuntimeError("source ordering requires both completed discoveries")
        self.container.candidates = tuple(
            Candidate(path.stem, "builtin") for path in sorted(self.container.builtin_entries)
        ) + tuple(Candidate(path.stem, "user") for path in sorted(self.container.user_entries))
        return self

    def materialize(self) -> tuple[Candidate, ...]:
        """Require candidates, including legitimate empty discovery."""
        if self.container.candidates is None:
            raise RuntimeError("discovery requires ordered candidates")
        return self.container.candidates
