"""Read immutable builtin authoring data through the explicit asset store."""

from typing import Self

from backend_logic.storage.files import FileStore
from backend_logic.storage.paths import UnsafePathError

from ...decode import run as decoding
from ...decode.contracts import Input as DecodeInput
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
        """Require input; admit a confined filename component without changing its identity."""
        if self.container.input is None:
            raise RuntimeError("validate_name requires input")
        name = self.container.input.name
        if name in {"", ".", ".."} or any(
            character in name for character in ("/", "\\", "\0", ":")
        ):
            raise UnsafePathError("Scenario name must be a confined filename component")
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        """Require validated input; set relative_path beneath the supplied asset root."""
        if self.container.input is None:
            raise RuntimeError("resolve_path requires input")
        self.container.relative_path = f"{directory}/{self.container.input.name}{suffix}"
        return self

    def read_document(self, *, assets: FileStore) -> Self:
        """Require relative_path; set document via read only. Never create an asset directory."""
        if self.container.relative_path is None:
            raise RuntimeError("read_document requires a resolved path")
        self.container.document = DecodeInput(assets.read_json(self.container.relative_path))
        return self

    def decode_definition(self) -> Self:
        """Require document; share the decoder, not mutable-store locking or fallback rules."""
        if self.container.document is None:
            raise RuntimeError("decode_definition requires a read document")
        self.container.definition = decoding.run(self.container.document).definition
        return self

    def materialize(self) -> Output:
        """Require definition; return authoring data without resolving runtime resources."""
        if self.container.definition is None:
            raise RuntimeError("materialize requires a decoded definition")
        return Output(self.container.definition)
