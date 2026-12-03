from typing import Self

from ...history.partition import run as partitioning
from ...history.partition.contracts import Input as PartitionInput
from ...history.partition.contracts import NotNeeded
from .container import Container
from .contracts import Input, Output, Retained, Skipped


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_window(self) -> Self:
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Retention window requires empty stage and input")
        initial.history.validate()
        # Distinct turn numbers, one input each: the Source counts turns, not records.
        turns = len(initial.history.inputs)
        keep = int(initial.keep_recent)
        pressure = initial.pressure
        # Under real pressure the configured window must not block the automatic
        # compaction it exists to serve: shrink it to the recent half, never below 4
        # turns (runner 3391-3404). Strictly above the threshold, and only for a
        # history long enough (more than 8) to be worth shrinking.
        adapted = (
            initial.trigger == "automatic"
            and pressure is not None
            and pressure.estimated_context > pressure.threshold
            and turns <= keep
            and turns > 8
        )
        self.container.keep_recent = max(4, turns // 2) if adapted else keep
        self.container.adapted = adapted
        self.container.stage = "windowed"
        return self

    def partition(self) -> Self:
        initial, keep = self.container.input, self.container.keep_recent
        adapted = self.container.adapted
        if self.container.stage != "windowed" or initial is None or keep is None or adapted is None:
            raise RuntimeError("Partition requires a selected window")
        cut = partitioning.run(PartitionInput(initial.history, keep))
        if isinstance(cut, NotNeeded):
            self.container.output = Skipped(
                # The block is reported only when the gate measured the context (runner 3406-3410).
                "blocked_by_retention_window"
                if initial.trigger == "automatic" and initial.pressure is not None
                else "not_needed",
                "History smaller than the retained window.",
            )
        else:
            self.container.output = Retained(keep, adapted, cut)
        self.container.stage = "partitioned"
        return self

    def materialize(self) -> Output:
        if self.container.stage != "partitioned" or self.container.output is None:
            raise RuntimeError("Retention has not completed")
        return self.container.output
