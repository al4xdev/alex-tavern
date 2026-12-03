import hashlib
import json
from typing import Self

from ....state.history_encode import run as history_encoding
from ..contracts import Checkpoint
from ..schema import CHECKPOINT_SCHEMA_VERSION
from ..wire import encode_checkpoint
from .container import Container
from .contracts import EncodedCheckpoint


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Checkpoint) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def confirm_version(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Checkpoint encoding requires input")
        if (
            type(self.container.input.schema_version) is not int
            or self.container.input.schema_version != CHECKPOINT_SCHEMA_VERSION
        ):
            raise ValueError("Unsupported compaction checkpoint schema")
        self.container.input.before_history.validate()
        return self

    def validate_and_encode(self) -> Self:
        """Require checkpoint; set detached current wire bytes with checked original hashes.

        No I/O. The before-history/summary hashes are recomputed with the admission formula
        (canonical history image; canonical JSON of the summary) so a checkpoint that could
        not restore is never written. Bytes: indent 2, non-ASCII kept, trailing newline.
        """
        checkpoint = self.container.input
        if checkpoint is None:
            raise RuntimeError("Checkpoint encoding requires input")
        image = history_encoding.run(checkpoint.before_history)
        if hashlib.sha256(image.canonical_json).hexdigest() != checkpoint.before_history_hash:
            raise ValueError("Original compaction history checksum mismatch")
        summary = json.dumps(
            checkpoint.before_story_summary,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if hashlib.sha256(summary).hexdigest() != checkpoint.before_story_summary_hash:
            raise ValueError("Original compaction summary checksum mismatch")
        text = json.dumps(
            encode_checkpoint(checkpoint), ensure_ascii=False, allow_nan=False, indent=2
        )
        self.container.output = EncodedCheckpoint((text + "\n").encode("utf-8"))
        return self

    def materialize(self) -> EncodedCheckpoint:
        if self.container.output is None:
            raise RuntimeError("Checkpoint encoding requires validated bytes")
        return self.container.output
