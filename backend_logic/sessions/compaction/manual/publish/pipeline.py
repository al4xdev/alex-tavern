from typing import Self

from backend_logic.storage.files import FileStore

from ....publish import run as publishing
from ....publish.contracts import Announce, Output
from ....publish.contracts import Input as PublishInput
from ...checkpoint.admit import run as admitting
from ...checkpoint.admit.contracts import Input as AdmitInput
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

    def confirm_binding(self) -> Self:
        """One revision advance, this checkpoint on the stack top, an admissible checkpoint.

        The Source also ran `game_state_to_dict` first; the state codec does that here.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Manual publication requires a candidate")
        candidate, checkpoint = initial.candidate, initial.checkpoint
        if (
            type(initial.base_revision) is not int
            or type(candidate.revision) is not int
            or initial.base_revision < 0
            or candidate.revision != initial.base_revision + 1
        ):
            raise ValueError("Manual compaction requires exactly one revision advance")
        stack = candidate.compaction_stack
        if not stack:
            raise ValueError("Compaction publication revision/identity mismatch")
        entry = stack[-1]
        if (
            entry.checkpoint_id != checkpoint.checkpoint_id
            or entry.committed_revision != candidate.revision
            or entry.trigger != "manual"
            or checkpoint.base_revision != initial.base_revision
        ):
            raise ValueError("Compaction publication revision/identity mismatch")
        candidate.history.validate()
        admitting.run(
            AdmitInput(checkpoint, entry, stack[-2].checkpoint_id if len(stack) > 1 else None)
        )
        self.container.binding_confirmed = True
        return self

    def publish(self, *, store: FileStore, announce: Announce) -> Self:
        initial = self.container.input
        if initial is None or not self.container.binding_confirmed:
            raise RuntimeError("Manual publication requires a bound candidate")
        self.container.output = publishing.run(
            PublishInput(initial.candidate, initial.checkpoint), store=store, announce=announce
        )
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("Manual publication requires durable state")
        return self.container.output
