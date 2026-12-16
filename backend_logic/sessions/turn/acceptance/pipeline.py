from typing import Self

from .container import Container
from .contracts import Input, NeedsFinalization, NoInputAccepted, Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Input acceptance requires a completed resolution loop")
        initial = self.container.input
        count, draft = initial.accepted_resolution_count, initial.draft
        if type(count) is not int or count < 0:
            raise ValueError("Accepted resolution count must be a nonnegative integer")
        draft.state.history.validate()
        if draft.state.revision != draft.base_revision or not draft.state.history.inputs:
            raise ValueError("Input draft advanced revision or lost its owned group")
        owned = draft.state.history.inputs[-1]
        if (
            owned.turn_number != draft.turn_number
            or owned.before != draft.anchor
            or owned.automatic_compaction_checkpoint_id
            != (draft.checkpoint.checkpoint_id if draft.checkpoint is not None else None)
        ):
            raise ValueError("Input draft no longer matches its prepared binding")
        # Source1451/1476: text alone qualifies, as does a silent accepted beat.
        # Schema33's empty pending group is NOT evidence that either occurred.
        self.container.output = (
            NeedsFinalization(planning_required=count > 0)
            if count or owned.records
            else NoInputAccepted()
        )
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("Input acceptance has not completed")
        return self.container.output
