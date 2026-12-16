from copy import deepcopy
from typing import Self

from ....state.history import InputHistory
from .container import Container
from .contracts import Input, NotNeeded, Output, Partition


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def partition(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("History partition requires input")
        initial = self.container.input
        initial.history.validate()
        if type(initial.keep_recent) is not int or initial.keep_recent < 1:
            raise ValueError("Compaction must retain at least one input")
        records = initial.history.inputs
        if len(records) <= initial.keep_recent:
            self.container.output = NotNeeded()
        else:
            cutoff = records[-initial.keep_recent].turn_number
            self.container.output = Partition(
                cutoff,
                initial.history.current_turn_number,
                deepcopy(records[: -initial.keep_recent]),
                InputHistory(cutoff - 1, deepcopy(records[-initial.keep_recent :])),
            )
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("History partition has not completed")
        return self.container.output
