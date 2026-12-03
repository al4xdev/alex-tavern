from typing import Self

from backend_logic.storage.files import FileStore
from backend_logic.storage.paths import validate_identity

from ...publish import run as publishing
from ...publish.contracts import Input as PublishInput
from ...publish.contracts import Output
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
        """Validate publication ownership, not the missing physical/front/schema admissions."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Publication requires whole-input candidate")
        validate_identity(initial.candidate.session_id)
        if (
            type(initial.base_revision) is not int
            or type(initial.candidate.revision) is not int
            or initial.base_revision < 0
            or initial.candidate.revision != initial.base_revision + 1
        ):
            raise ValueError("Whole-input publication requires exactly one revision advance")
        initial.candidate.history.validate()
        if (
            type(initial.turn_number) is not int
            or initial.turn_number < 1
            or not initial.candidate.history.inputs
            or initial.candidate.history.current_turn_number != initial.turn_number
        ):
            raise ValueError("Publication requires the last owned input in candidate history")
        owned = initial.candidate.history.inputs[-1]
        # The caller proves acceptance/admission. Empty text records are not an empty input.
        if owned.before != initial.anchor:
            raise ValueError("Whole input requires one shared pre-input undo anchor")
        checkpoint = initial.checkpoint
        if owned.automatic_compaction_checkpoint_id != (
            checkpoint.checkpoint_id if checkpoint is not None else None
        ):
            raise ValueError("Checkpoint must bind the whole input")
        if checkpoint is not None:
            validate_identity(checkpoint.checkpoint_id)
            stack = initial.candidate.compaction_stack
            if not stack:
                raise ValueError("Checkpoint publication requires a staged stack reference")
            entry = stack[-1]
            parent = stack[-2].checkpoint_id if len(stack) > 1 else None
            if (
                checkpoint.trigger != "automatic"
                or entry.trigger != "automatic"
                or checkpoint.checkpoint_id != entry.checkpoint_id
                or checkpoint.parent_id != parent
                or entry.parent_id != parent
                or checkpoint.base_revision != initial.base_revision
                or entry.committed_revision != initial.candidate.revision
                or checkpoint.cutoff_turn_number != entry.cutoff_turn_number
                or checkpoint.max_turn_number != entry.max_turn_number
                or checkpoint.max_turn_number + 1 != initial.turn_number
            ):
                raise ValueError("Automatic checkpoint revision/identity/turn binding mismatch")
        self.container.binding_confirmed = True
        return self

    def publish(self, *, store: FileStore) -> Self:
        """Require a confirmed binding; the shared frontier writes checkpoint then state."""
        initial = self.container.input
        if initial is None or not self.container.binding_confirmed:
            raise RuntimeError("Publication requires a bound candidate")
        self.container.output = publishing.run(
            PublishInput(initial.candidate, initial.checkpoint), store=store
        )
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("Whole-input publication requires durable state")
        return self.container.output
