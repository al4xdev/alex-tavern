"""Delete mutable scenarios; distinguish missing files from unattempted removal."""

from typing import Self

from backend_logic.storage.files import FileStore
from backend_logic.storage.paths import UnsafePathError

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

    def validate_name(self) -> Self:
        """Require input; admit a confined filename component without changing identity."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("validate_name requires input")
        if (
            not initial.name.strip()
            or initial.name in {".", ".."}
            or any(character in initial.name for character in ("/", "\\", ":"))
            or any(ord(character) < 32 or ord(character) == 127 for character in initial.name)
        ):
            raise UnsafePathError("Scenario name must be a confined filename component")
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        """Require validated input; set relative_path beneath the supplied mutable store."""
        self.validate_name()
        initial = self.container.input
        if initial is None:
            raise RuntimeError("resolve_path requires input")
        if (
            any(part in {"", ".", ".."} for part in directory.split("/"))
            or any(character in directory + suffix for character in ("\\", ":"))
            or "/" in suffix
            or any(ord(character) < 32 or ord(character) == 127 for character in directory + suffix)
        ):
            raise UnsafePathError("Scenario location must remain beneath the mutable store")
        self.container.relative_path = f"{directory}/{initial.name}{suffix}"
        return self

    def remove_document(self, *, store: FileStore) -> Self:
        """Require relative_path and named lock; set removed, preserving missing vs I/O failure.

        This is not a session delete and must not remove sessions, presets or builtin assets.
        """
        relative_path = self.container.relative_path
        if relative_path is None:
            raise RuntimeError("remove_document requires a resolved path")
        path = store.path(relative_path)
        if path.exists():
            # Preserve the source distinction: an unlink failure, even a disappearance
            # after exists(), is not a successful observation of an absent scenario.
            path.unlink()
            self.container.removed = True
        else:
            self.container.removed = False
        return self

    def materialize(self) -> Output:
        """Require input and a completed removal observation; never infer success from None."""
        initial = self.container.input
        removed = self.container.removed
        if initial is None or removed is None:
            raise RuntimeError("materialize requires input and a completed removal observation")
        return Output(name=initial.name, removed=removed)
