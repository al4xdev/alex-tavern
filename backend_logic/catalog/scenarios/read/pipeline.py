"""Read mutable scenario authoring data under the caller's named lock."""

from typing import Self

from backend_logic.storage.files import FileStore
from backend_logic.storage.paths import UnsafePathError

from ..decode import run as decoding
from ..decode.contracts import Input as DecodeInput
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
        _validate_component(self.container.input.name)
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        """Require validated input; set relative_path. No root lookup or filesystem I/O."""
        if self.container.input is None:
            raise RuntimeError("resolve_path requires input")
        self.validate_name()
        for component in directory.split("/"):
            _validate_component(component)
        filename = f"{self.container.input.name}{suffix}"
        _validate_component(filename)
        self.container.relative_path = f"{directory}/{filename}"
        return self

    def read_document(self, *, store: FileStore) -> Self:
        """Require relative_path and caller-held named lock; set document, including JSON null."""
        if self.container.relative_path is None:
            raise RuntimeError("read_document requires a resolved path")
        # The wrapper distinguishes a JSON null from a read not yet performed.
        # FileStore failures remain failures; no builtin lookup or synthetic document.
        self.container.document = DecodeInput(store.read_json(self.container.relative_path))
        return self

    def decode_definition(self) -> Self:
        """Require document; delegate to the shared authored-field decoder and set definition."""
        if self.container.document is None:
            raise RuntimeError("decode_definition requires a read document")
        self.container.definition = decoding.run(self.container.document).definition
        return self

    def materialize(self) -> Output:
        """Require definition; return authoring data, not a character-visible projection."""
        if self.container.definition is None:
            raise RuntimeError("materialize requires a decoded definition")
        return Output(definition=self.container.definition)


def _validate_component(value: str) -> None:
    """Keep Unicode/spaces/case intact while enforcing the store and lock boundary."""
    if (
        not value.strip()
        or value in {".", ".."}
        or any(character in value for character in ("/", "\\", ":"))
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise UnsafePathError("Scenario paths require confined filename components")
