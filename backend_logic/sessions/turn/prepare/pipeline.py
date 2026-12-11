from copy import deepcopy
from typing import Self

from ..input.contracts import InputObserver
from ..input.records import run as recording
from ..input.records.contracts import Input as RecordInput
from ..input.resolve import run as resolving
from ..input.resolve.contracts import Input as ResolveInput
from ..input.snapshot import run as snapshotting
from .container import Container
from .contracts import Input, PreparedInput


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def isolate(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Preparation requires loaded state and checked submission")
        state = self.container.input.state
        state.history.validate()
        self.container.before = deepcopy(state)
        self.container.base_revision = state.revision
        self.container.turn_number = state.history.current_turn_number + 1
        return self

    async def resolve_input(self, *, observer: InputObserver) -> Self:
        if (
            self.container.input is None
            or self.container.before is None
            or self.container.turn_number is None
        ):
            raise RuntimeError("Input resolution requires an isolated loaded state")
        self.container.move = await resolving.run(
            ResolveInput(
                self.container.before, self.container.turn_number, self.container.input.checked
            ),
            observer=observer,
        )
        return self

    def capture_anchor(self) -> Self:
        if (
            self.container.input is None
            or self.container.before is None
            or self.container.move is None
        ):
            raise RuntimeError("Anchor capture requires resolved input")
        self.container.anchor = snapshotting.run(self.container.before)
        return self

    def collect_records(self) -> Self:
        if (
            self.container.before is None
            or self.container.move is None
            or self.container.anchor is None
        ):
            raise RuntimeError("Record collection requires the pre-compaction anchor")
        self.container.records = recording.run(
            RecordInput(self.container.before, self.container.move)
        )
        return self

    def materialize(self) -> PreparedInput:
        if (
            self.container.before is None
            or self.container.base_revision is None
            or self.container.turn_number is None
            or self.container.anchor is None
            or self.container.move is None
            or self.container.records is None
        ):
            raise RuntimeError("Input preparation has not completed")
        return PreparedInput(
            self.container.before,
            self.container.base_revision,
            self.container.turn_number,
            self.container.anchor,
            self.container.move,
            self.container.records,
        )
