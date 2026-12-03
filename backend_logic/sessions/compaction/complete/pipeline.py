from copy import deepcopy
from typing import Self

from ..prepare.progress.emitter import Emitter
from .container import Container
from .contracts import AfterCommit, AfterCommitContext, CompactLog, CompactRecord, Input, Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def record(self, log: CompactLog) -> Self:
        """The `compact` debug entry, written only after the state is durable."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Compaction record requires a published compaction")
        result = initial.result
        if result.compaction_id != (
            initial.state.compaction_stack[-1].checkpoint_id
            if initial.state.compaction_stack
            else None
        ):
            raise ValueError("Completion must describe the published stack top")
        log.record(
            CompactRecord(
                initial.state.session_id,
                initial.max_turn_number + 1
                if result.trigger == "automatic"
                else result.cutoff_turn_number,
                result.trigger,
                result.compaction_id,
                result.cutoff_turn_number,
                result.evicted_records,
                result.kept_records,
                result.estimated_context,
                result.threshold,
            )
        )
        self.container.stage = "recorded"
        return self

    async def notify(self, after_commit: AfterCommit) -> Self:
        initial = self.container.input
        if self.container.stage != "recorded" or initial is None:
            raise RuntimeError("After-commit notification requires the compact record")
        await after_commit(
            AfterCommitContext(
                deepcopy(initial.state),
                initial.result.cutoff_turn_number,
                initial.result.evicted_records,
                initial.result,
            )
        )
        self.container.stage = "notified"
        return self

    def announce(self, emitter: Emitter) -> Self:
        """`completed` comes last, after the hooks (runner.py 3612-3614)."""
        initial = self.container.input
        if self.container.stage != "notified" or initial is None:
            raise RuntimeError("Completion event requires the after-commit notification")
        emitter.emit(
            "completed", initial.completed_units, initial.total_units, result=initial.result
        )
        self.container.stage = "completed"
        return self

    def materialize(self) -> Output:
        initial = self.container.input
        if self.container.stage != "completed" or initial is None:
            raise RuntimeError("Compaction completion has not finished")
        return initial.result
