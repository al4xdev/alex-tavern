import hashlib
import json
from copy import deepcopy
from typing import Self

from ....state.history import InputHistory
from ....state.history_encode import run as encoding
from ...checkpoint.admit import run as admission
from ...checkpoint.admit.contracts import Input as CheckpointInput
from .container import Container
from .contracts import Input, RestoredHistory


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def admit_checkpoint(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("History restore requires input")
        initial = self.container.input
        self.container.before = admission.run(
            CheckpointInput(initial.checkpoint, initial.entry, initial.expected_parent)
        )
        return self

    def split_current(self) -> Self:
        if self.container.input is None or self.container.before is None:
            raise RuntimeError("History split requires an admitted checkpoint")
        initial = self.container.input
        initial.history.validate()
        if initial.history.compacted_through != initial.checkpoint.cutoff_turn_number - 1:
            raise ValueError("Compacted history boundary diverged")
        self.container.prefix = InputHistory(
            initial.history.compacted_through,
            deepcopy(
                [
                    item
                    for item in initial.history.inputs
                    if item.turn_number <= initial.checkpoint.max_turn_number
                ]
            ),
        )
        self.container.later = deepcopy(
            [
                item
                for item in initial.history.inputs
                if item.turn_number > initial.checkpoint.max_turn_number
            ]
        )
        return self

    def verify_current_hashes(self) -> Self:
        if self.container.input is None or self.container.prefix is None:
            raise RuntimeError("History checksum requires the current prefix")
        initial = self.container.input
        image = encoding.run(self.container.prefix)
        if (
            hashlib.sha256(image.canonical_json).hexdigest()
            != initial.checkpoint.after_history_hash
        ):
            raise ValueError("Compacted history prefix diverged")
        summary = json.dumps(
            initial.story_summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        if hashlib.sha256(summary).hexdigest() != initial.checkpoint.after_story_summary_hash:
            raise ValueError("Story summary diverged after compaction")
        self.container.hashes_confirmed = True
        return self

    def stitch(self) -> Self:
        if (
            self.container.input is None
            or self.container.before is None
            or self.container.prefix is None
            or self.container.later is None
            or not self.container.hashes_confirmed
        ):
            raise RuntimeError("History stitching requires validated before/current prefixes")
        history = InputHistory(
            self.container.before.compacted_through,
            [*self.container.before.inputs, *self.container.later],
        )
        for item in history.inputs:
            if item.automatic_compaction_checkpoint_id == self.container.input.entry.checkpoint_id:
                item.automatic_compaction_checkpoint_id = None
        history.validate()
        self.container.output = RestoredHistory(
            history,
            self.container.input.checkpoint.before_story_summary,
            sum(len(item.records) for item in self.container.before.inputs)
            - sum(len(item.records) for item in self.container.prefix.inputs),
            history.current_turn_number,
        )
        return self

    def materialize(self) -> RestoredHistory:
        if self.container.output is None:
            raise RuntimeError("History restoration has not completed")
        return self.container.output
