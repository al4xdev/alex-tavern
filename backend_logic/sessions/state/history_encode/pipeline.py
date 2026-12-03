import json
from typing import Self

from ..history import InputHistory
from ..wire.history import encode_history
from .container import Container
from .contracts import HistoryImage


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputHistory) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def confirm_timeline(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("History encoding requires input")
        self.container.input.validate()
        return self

    def encode_current_timeline(self) -> Self:
        """The same history wire as the state document, in canonical JSON for hashing.

        Canonical as Source compaction.canonical_hash: sorted keys, compact separators,
        non-ASCII kept. One serializer for state and checkpoints, never a second one.
        """
        if self.container.input is None:
            raise RuntimeError("History encoding requires input")
        text = json.dumps(
            encode_history(self.container.input),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        self.container.output = HistoryImage(text.encode("utf-8"))
        return self

    def materialize(self) -> HistoryImage:
        if self.container.output is None:
            raise RuntimeError("History encoding requires completed canonical JSON")
        return self.container.output
