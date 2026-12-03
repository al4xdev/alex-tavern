from copy import deepcopy
from typing import Self

from backend_logic.roles.historian.prompt.contracts import Event
from backend_logic.roles.historian.prompt.contracts import Input as PromptInput
from backend_logic.roles.historian.select.run import run as select_public
from backend_logic.roles.historian.summary.contracts import Input as SummaryInput
from backend_logic.roles.historian.summary.contracts import ModelCall
from backend_logic.roles.historian.summary.run import run as summarize

from ...history.partition.contracts import Partition
from ..assemble import run as assembling
from ..assemble.contracts import Draft, HistoryEncoder
from ..assemble.contracts import Input as AssembleInput
from ..contracts import Report
from ..progress.emitter import Emitter
from ..retention import run as retaining
from ..retention.contracts import Input as RetentionInput
from ..retention.contracts import Retained
from .container import Container
from .contracts import BeforeCommit, Input, Output, Prepared


def _events(partition: Partition) -> tuple[Event, ...]:
    """Every evicted record, in order; the Historian's prompt decides what is public."""
    return tuple(
        Event(
            item.turn_number,
            record.speaker,
            record.content_type,
            record.content,
            None if record.audience is None else tuple(record.audience),
        )
        for item in partition.evicted
        for record in item.records
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    @property
    def skipped(self) -> bool:
        return self.container.stage == "skipped"

    def check_window(self, emitter: Emitter) -> Self:
        """Require empty/input; announce `checking`, then either skip or keep the partition.

        The emitter belongs to the caller: publication continues its sequence.
        """
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Compaction preparation requires empty stage and input")
        if emitter.operation_id != initial.binding.checkpoint_id or emitter.sequence != 0:
            raise ValueError("Compaction progress must be a fresh emitter for this checkpoint")
        self.container.emitter = emitter
        emitter.emit("checking", 0, 0)
        pressure = initial.pressure
        outcome = retaining.run(
            RetentionInput(
                initial.before.history, initial.binding.trigger, initial.keep_recent, pressure
            )
        )
        if isinstance(outcome, Retained):
            self.container.partition = outcome.partition
            self.container.stage = "retained"
            return self
        report = Report(
            outcome.status,
            initial.binding.trigger,
            outcome.reason,
            pressure.estimated_context if pressure is not None else None,
            pressure.threshold if pressure is not None else None,
            initial.context_max,
            initial.binding.stack_depth,
        )
        emitter.emit("skipped", 0, 0, result=report)
        self.container.output = report
        self.container.stage = "skipped"
        return self

    def announce(self) -> Self:
        """Require retained; at most one model unit, the world summary.

        Private memory has no fan-out. The Historian is called only when some evicted
        record is public history, so an eviction of whispers and thoughts announces zero
        units instead of a unit that never completes.
        """
        emitter, partition = self.container.emitter, self.container.partition
        if self.container.stage != "retained" or emitter is None or partition is None:
            raise RuntimeError("Summary announcement requires a retained window")
        self.container.total_units = 1 if select_public(_events(partition)) else 0
        emitter.emit("summarizing", 0, self.container.total_units)
        self.container.stage = "announced"
        return self

    async def summarize(self, call: ModelCall) -> Self:
        """Require announced; the Historian call, whose failure propagates unchanged."""
        initial, partition = self.container.input, self.container.partition
        if self.container.stage != "announced" or initial is None or partition is None:
            raise RuntimeError("Summary requires an announced window")

        def model_completed(agent: str) -> None:
            emitter = self.container.emitter
            if emitter is None:
                raise RuntimeError("Model completion without an emitter")
            self.container.completed_units += 1
            emitter.emit(
                "model_completed",
                self.container.completed_units,
                self.container.total_units,
                agent=agent,
            )

        self.container.summary = await summarize(
            SummaryInput(
                PromptInput(
                    initial.before.story_summary,
                    initial.narrator_directives,
                    initial.references,
                    _events(partition),
                ),
                initial.session_id,
                initial.turn_number
                if initial.turn_number is not None
                else partition.cutoff_turn_number,
                initial.output_tokens,
            ),
            call=call,
            completed=model_completed,
        )
        self.container.stage = "summarized"
        return self

    def draft(self) -> Self:
        """Require summarized; the draft starts as the kept suffix, detached by copy."""
        initial, partition = self.container.input, self.container.partition
        summary = self.container.summary
        if self.container.stage != "summarized" or initial is None or partition is None:
            raise RuntimeError("Draft requires a summary")
        if summary is None:
            raise RuntimeError("Draft requires a summary")
        self.container.draft = Draft(
            deepcopy(partition.kept), summary, deepcopy(initial.before.plugins)
        )
        self.container.stage = "drafted"
        return self

    async def before_commit(self, hook: BeforeCommit) -> Self:
        """Require drafted; announce `before_commit`, then let the step replace the draft."""
        emitter, draft = self.container.emitter, self.container.draft
        if self.container.stage != "drafted" or emitter is None or draft is None:
            raise RuntimeError("Before-commit requires a draft")
        emitter.emit("before_commit", self.container.completed_units, self.container.total_units)
        self.container.draft = await hook(deepcopy(draft))
        self.container.stage = "hooked"
        return self

    def assemble(self, encode: HistoryEncoder) -> Self:
        """Require hooked; checkpoint, entry and result, or a refusal of an unpublishable draft."""
        initial, partition = self.container.input, self.container.partition
        draft = self.container.draft
        if self.container.stage != "hooked" or initial is None or partition is None:
            raise RuntimeError("Assembly requires a hooked draft")
        if draft is None:
            raise RuntimeError("Assembly requires a hooked draft")
        self.container.output = Prepared(
            assembling.run(
                AssembleInput(
                    initial.binding,
                    initial.before,
                    partition,
                    draft,
                    initial.pressure,
                    initial.context_max,
                ),
                encode=encode,
            ),
            self.container.completed_units,
            self.container.total_units,
        )
        self.container.stage = "assembled"
        return self

    def fail(self, error: BaseException) -> None:
        """Report the failure of the summary stages; the caller re-raises (runner 3536-3538)."""
        emitter = self.container.emitter
        if emitter is None:
            raise RuntimeError("Failure without an emitter")
        emitter.emit(
            "failed", self.container.completed_units, self.container.total_units, error=error
        )

    def materialize(self) -> Output:
        if self.container.stage not in ("skipped", "assembled") or self.container.output is None:
            raise RuntimeError("Compaction preparation has not completed")
        return self.container.output
