import hashlib
import json
from copy import deepcopy
from typing import Self

from ...compaction.checkpoint.admit import run as admission
from ...compaction.checkpoint.admit.contracts import Input as CheckpointInput
from ...state.history import InputRecord
from ...state.history_encode import run as encoding
from .container import Container
from .contracts import Input, InputDraft


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def confirm_binding(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Input draft requires a prepared frame")
        frame = self.container.input.prepared
        frame.before.history.validate()
        if (
            frame.before.revision != frame.base_revision
            or frame.before.history.current_turn_number + 1 != frame.turn_number
        ):
            raise ValueError("Prepared input revision or step changed")
        compacted = self.container.input.compaction
        if compacted is not None:
            checkpoint, entry = compacted.checkpoint, compacted.entry
            stack = frame.before.compaction_stack
            if (
                entry.trigger != "automatic"
                or checkpoint.base_revision != frame.base_revision
                or checkpoint.max_turn_number + 1 != frame.turn_number
            ):
                raise ValueError("Compaction does not belong to this input frame")
            if any(previous.checkpoint_id == entry.checkpoint_id for previous in stack):
                raise ValueError("Compaction checkpoint is already referenced")
            before_history = admission.run(
                CheckpointInput(
                    checkpoint,
                    entry,
                    stack[-1].checkpoint_id if stack else None,
                )
            )
            if (
                before_history != frame.before.history
                or checkpoint.before_story_summary != frame.before.story_summary
            ):
                raise ValueError("Compaction before-image differs from the input baseline")
            compacted.history.validate()
            if (
                compacted.history.compacted_through != checkpoint.cutoff_turn_number - 1
                or compacted.history.current_turn_number != checkpoint.max_turn_number
            ):
                raise ValueError("Compaction changed the retained input range")
            image = encoding.run(compacted.history)
            if hashlib.sha256(image.canonical_json).hexdigest() != checkpoint.after_history_hash:
                raise ValueError("Compaction after-history checksum mismatch")
            summary = json.dumps(
                compacted.story_summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
            if hashlib.sha256(summary).hexdigest() != checkpoint.after_story_summary_hash:
                raise ValueError("Compaction after-summary checksum mismatch")
        self.container.compaction_confirmed = True
        return self

    def isolate_state(self) -> Self:
        if self.container.input is None or not self.container.compaction_confirmed:
            raise RuntimeError("Draft isolation requires a confirmed compaction choice")
        self.container.state = deepcopy(self.container.input.prepared.before)
        compacted = self.container.input.compaction
        if compacted is not None:
            self.container.state.history = deepcopy(compacted.history)
            self.container.state.story_summary = compacted.story_summary
            self.container.state.plugin_state = deepcopy(compacted.plugin_state)
            self.container.state.compaction_stack.append(deepcopy(compacted.entry))
        return self

    def attach_input(self) -> Self:
        if self.container.input is None or self.container.state is None:
            raise RuntimeError("Attaching input requires an isolated state")
        frame = self.container.input.prepared
        compacted = self.container.input.compaction
        self.container.state.history.inputs.append(
            InputRecord(
                frame.turn_number,
                deepcopy(frame.anchor),
                compacted.checkpoint.checkpoint_id if compacted is not None else None,
                deepcopy(frame.records),
            )
        )
        self.container.state.history.validate()
        self.container.input_attached = True
        return self

    def materialize(self) -> InputDraft:
        if (
            self.container.input is None
            or self.container.state is None
            or not self.container.input_attached
        ):
            raise RuntimeError("Input draft has not completed")
        frame = self.container.input.prepared
        compacted = self.container.input.compaction
        return InputDraft(
            self.container.state,
            frame.base_revision,
            frame.turn_number,
            deepcopy(frame.anchor),
            frame.move,
            deepcopy(compacted.checkpoint) if compacted is not None else None,
        )
