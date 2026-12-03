import hashlib
import json
from copy import deepcopy
from typing import Self

from ....state.history import CompactionEntry
from ...checkpoint.contracts import Checkpoint
from ...checkpoint.schema import CHECKPOINT_SCHEMA_VERSION
from ...contracts import CompactedState
from ..contracts import Compacted
from ..plugin_delta.contracts import Input as DeltaInput
from ..plugin_delta.run import run as compute_delta
from .container import Container
from .contracts import Assembled, Hashes, HistoryEncoder, Input


def _summary_digest(summary: str) -> str:
    # The Source hashed the JSON text of the bare string (compaction.py 64-71).
    text = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def confirm_inputs(self) -> Self:
        """Require empty/input; accept only a draft the checkpoint admission would accept.

        The Source let the pre-commit step return any history and any summary type (segment18
        cases 6 and 12b) and found out at publication. Here the turn counter must survive and
        the evicted prefix must stay evicted; restoration depends on both.
        """
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Compaction assembly requires empty stage and input")
        binding, before, partition, draft = (
            initial.binding,
            initial.before,
            initial.partition,
            initial.draft,
        )
        for number in (binding.base_revision, binding.stack_depth):
            if type(number) is not int or number < 0:
                raise ValueError("Compaction counters must be nonnegative integers")
        if not binding.checkpoint_id:
            raise ValueError("Compaction requires a checkpoint id")
        if (binding.parent_id is None) != (binding.stack_depth == 0):
            raise ValueError("Compaction parent must exist exactly when the stack is not empty")
        if type(before.story_summary) is not str or type(draft.story_summary) is not str:
            raise TypeError("Story summary must be text")
        before.history.validate()
        draft.history.validate()
        cutoff, last = partition.cutoff_turn_number, partition.max_turn_number
        if last != before.history.current_turn_number:
            raise ValueError("Partition does not belong to the history being compacted")
        if not before.history.compacted_through + 1 < cutoff <= last:
            raise ValueError("Compaction must evict a nonempty prefix and retain an input suffix")
        if draft.history.current_turn_number != last:
            raise ValueError("Compaction cannot change the current turn number")
        if draft.history.compacted_through < cutoff - 1:
            raise ValueError("Compaction cannot restore evicted inputs")
        self.container.stage = "confirmed"
        return self

    def diff_plugins(self) -> Self:
        """Require confirmed; the reversible plugin-document difference of before and draft."""
        initial = self.container.input
        if self.container.stage != "confirmed" or initial is None:
            raise RuntimeError("Plugin difference requires a confirmed draft")
        self.container.deltas = compute_delta(
            DeltaInput(initial.before.plugins, initial.draft.plugins)
        )
        self.container.stage = "diffed"
        return self

    def hash_states(self, encode: HistoryEncoder) -> Self:
        """Require diffed; checksums of both sides, history over the canonical wire."""
        initial = self.container.input
        if self.container.stage != "diffed" or initial is None:
            raise RuntimeError("Compaction checksums require a plugin difference")
        self.container.hashes = Hashes(
            hashlib.sha256(encode(initial.before.history).canonical_json).hexdigest(),
            _summary_digest(initial.before.story_summary),
            hashlib.sha256(encode(initial.draft.history).canonical_json).hexdigest(),
            _summary_digest(initial.draft.story_summary),
        )
        self.container.stage = "hashed"
        return self

    def bind(self) -> Self:
        """Require hashed; the checkpoint keeps the whole prior history, detached by copy."""
        initial = self.container.input
        hashes, deltas = self.container.hashes, self.container.deltas
        if self.container.stage != "hashed" or initial is None or hashes is None or deltas is None:
            raise RuntimeError("Compaction binding requires checksums")
        binding, partition = initial.binding, initial.partition
        checkpoint = Checkpoint(
            CHECKPOINT_SCHEMA_VERSION,
            binding.checkpoint_id,
            binding.parent_id,
            binding.trigger,
            binding.created_at,
            binding.base_revision,
            partition.cutoff_turn_number,
            partition.max_turn_number,
            deepcopy(initial.before.history),
            hashes.before_history,
            initial.before.story_summary,
            hashes.before_story_summary,
            hashes.after_history,
            hashes.after_story_summary,
            deltas,
        )
        entry = CompactionEntry(
            binding.checkpoint_id,
            binding.parent_id,
            binding.trigger,
            binding.created_at,
            partition.cutoff_turn_number,
            partition.max_turn_number,
            binding.base_revision + 1,
        )
        evicted = sum(len(item.records) for item in partition.evicted)
        kept = sum(len(item.records) for item in initial.draft.history.inputs)
        pressure = initial.pressure
        self.container.output = Assembled(
            CompactedState(
                deepcopy(initial.draft.history),
                initial.draft.story_summary,
                deepcopy(initial.draft.plugins),
                entry,
                checkpoint,
            ),
            Compacted(
                binding.trigger,
                binding.checkpoint_id,
                partition.cutoff_turn_number,
                evicted,
                kept,
                pressure.estimated_context if pressure is not None else None,
                pressure.threshold if pressure is not None else None,
                initial.context_max,
                binding.stack_depth + 1,
            ),
        )
        self.container.stage = "bound"
        return self

    def materialize(self) -> Assembled:
        if self.container.stage != "bound" or self.container.output is None:
            raise RuntimeError("Compaction assembly has not completed")
        return self.container.output
