import json
from typing import Self

from ..contracts import SessionState
from ..schema import SESSION_SCHEMA_VERSION
from ..wire.state import encode_state
from .container import Container
from .contracts import EncodedState


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: SessionState) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def confirm_version(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("State encoding requires input")
        if (
            type(self.container.input.schema_version) is not int
            or self.container.input.schema_version != SESSION_SCHEMA_VERSION
        ):
            raise ValueError("Unsupported session schema")
        self.container.input.history.validate()
        return self

    def validate_and_encode(self) -> Self:
        """Require input; encode detached wire bytes through the explicit record codecs.

        Pure: no effects/defaults/migration, never `asdict`. Bytes are the FileStore and
        Source `save_game` text: indent 2, non-ASCII kept, trailing newline. Cross-field
        domain admission (Source validate_game_fronts) is NOT repeated here yet.
        """
        if self.container.input is None:
            raise RuntimeError("State encoding requires input")
        text = json.dumps(
            encode_state(self.container.input), ensure_ascii=False, allow_nan=False, indent=2
        )
        self.container.output = EncodedState((text + "\n").encode("utf-8"))
        return self

    def materialize(self) -> EncodedState:
        if self.container.output is None:
            raise RuntimeError("State encoding requires completed validated bytes")
        return self.container.output
