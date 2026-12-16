import hashlib
import json
from copy import deepcopy
from typing import Self

from ....state.history import InputHistory
from ....state.history_encode import run as encoding
from ..schema import CHECKPOINT_SCHEMA_VERSION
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

    def confirm_metadata(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Checkpoint admission requires input")
        checkpoint, entry = self.container.input.checkpoint, self.container.input.entry
        if (
            type(checkpoint.schema_version) is not int
            or checkpoint.schema_version != CHECKPOINT_SCHEMA_VERSION
        ):
            raise ValueError("Unsupported compaction checkpoint schema")
        for number in (
            checkpoint.base_revision,
            entry.committed_revision,
            checkpoint.cutoff_turn_number,
            entry.cutoff_turn_number,
            checkpoint.max_turn_number,
            entry.max_turn_number,
        ):
            if type(number) is not int or number < 0:
                raise ValueError("Checkpoint counters must be nonnegative integers")
        if checkpoint.checkpoint_id != entry.checkpoint_id:
            raise ValueError("Compaction checkpoint identity mismatch")
        if (
            checkpoint.parent_id != self.container.input.expected_parent
            or entry.parent_id != self.container.input.expected_parent
        ):
            raise ValueError("Compaction checkpoint parent mismatch")
        if (
            checkpoint.trigger != entry.trigger
            or checkpoint.cutoff_turn_number != entry.cutoff_turn_number
            or checkpoint.max_turn_number != entry.max_turn_number
            or checkpoint.base_revision + 1 != entry.committed_revision
        ):
            raise ValueError("Compaction checkpoint metadata mismatch")
        checkpoint.before_history.validate()
        if (
            checkpoint.max_turn_number != checkpoint.before_history.current_turn_number
            or not checkpoint.before_history.compacted_through + 1
            < checkpoint.cutoff_turn_number
            <= checkpoint.max_turn_number
        ):
            raise ValueError("Checkpoint must evict a nonempty prefix and retain an input suffix")
        self.container.metadata_confirmed = True
        return self

    def verify_hashes(self) -> Self:
        if self.container.input is None or not self.container.metadata_confirmed:
            raise RuntimeError("Checkpoint checksums require confirmed metadata")
        checkpoint = self.container.input.checkpoint
        image = encoding.run(checkpoint.before_history)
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
        self.container.output = deepcopy(checkpoint.before_history)
        return self

    def materialize(self) -> InputHistory:
        if self.container.output is None:
            raise RuntimeError("Checkpoint admission requires validated immutable history")
        return self.container.output
