"""Save authored scenarios without discarding publication evidence or retrying writes."""

from typing import Self

from backend_logic.storage.files import AtomicWriteError, FileStore
from backend_logic.storage.paths import UnsafePathError

from .container import Container
from .contracts import Input, Output
from .encode import run as encoding


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate_name(self) -> Self:
        """Require input; admit a confined filename component, retaining its exact identity."""
        if self.container.input is None:
            raise RuntimeError("validate_name requires input")
        name = self.container.input.name
        if (
            not name.strip()
            or name in {".", ".."}
            or any(character in name for character in ("/", "\\", ":"))
            or any(ord(character) < 32 or ord(character) == 127 for character in name)
        ):
            raise UnsafePathError("Scenario name must be a confined filename component")
        return self

    def validate_preset_links(self) -> Self:
        """Require input; reject linking the same preset twice before any publication."""
        if self.container.input is None:
            raise RuntimeError("validate_preset_links requires input")
        links = self.container.input.definition.character_preset_ids.values()
        if len(set(links)) != len(links):
            raise ValueError("A scenario cannot link the same character preset twice.")
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        """Require validated input; set relative_path beneath the supplied mutable store."""
        if self.container.input is None:
            raise RuntimeError("resolve_path requires input")
        self.container.relative_path = f"{directory}/{self.container.input.name}{suffix}"
        return self

    def encode_definition(self) -> Self:
        """Require input; delegate authored-field serialization and set document, without I/O."""
        if self.container.input is None:
            raise RuntimeError("encode_definition requires input")
        self.container.document = encoding.run(self.container.input.definition).document
        return self

    def commit(self, *, store: FileStore) -> Self:
        """Require path/document and named lock; atomically publish and retain the receipt.

        Propagate AtomicWriteError with its publication state. No automatic retry or
        thread offload that could release the lock before a cancelled write finishes.
        """
        if self.container.relative_path is None or self.container.document is None:
            raise RuntimeError("commit requires path and document")
        try:
            self.container.receipt = store.write_json(
                self.container.relative_path, self.container.document
            )
        except AtomicWriteError as error:
            self.container.receipt = error.receipt
            raise
        return self

    def materialize(self) -> Output:
        """Require input/receipt; expose publication status without private filesystem paths."""
        if self.container.input is None or self.container.receipt is None:
            raise RuntimeError("materialize requires input and receipt")
        return Output(self.container.input.name, self.container.receipt.status)
