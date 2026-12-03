from copy import deepcopy
from typing import Self

from backend_logic.roles.director.references.capture import run as capturing
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput

from ..assemble.contracts import Before, Binding
from ..checkpoint_id import run as identifying
from ..checkpoint_id.contracts import Input as IdentityInput
from ..preparation.contracts import Input as PreparationInput
from .container import Container
from .contracts import Automatic, Input, Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def identify(self) -> Self:
        """Source `next_compaction_id` over the listing the caller made under the lock."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Compaction request requires input")
        self.container.checkpoint_id = identifying.run(IdentityInput(initial.backup_names))
        return self

    def bind(self) -> Self:
        """Parent is the stack top; the checkpoint records the revision it was taken from."""
        initial, checkpoint_id = self.container.input, self.container.checkpoint_id
        if initial is None or checkpoint_id is None:
            raise RuntimeError("Compaction binding requires a checkpoint id")
        stack = initial.state.compaction_stack
        self.container.binding = Binding(
            checkpoint_id,
            stack[-1].checkpoint_id if stack else None,
            "automatic" if isinstance(initial.occasion, Automatic) else "manual",
            initial.created_at,
            initial.state.revision,
            len(stack),
        )
        return self

    def copy_before(self) -> Self:
        """Detached copies: the preparation's draft must never alias the loaded session."""
        initial = self.container.input
        if initial is None or self.container.binding is None:
            raise RuntimeError("Compaction snapshot requires a binding")
        initial.state.history.validate()
        self.container.before = Before(
            deepcopy(initial.state.history),
            initial.state.story_summary,
            deepcopy(initial.state.plugin_state),
        )
        return self

    def reference(self) -> Self:
        """Every cast member, present or not: an evicted author may have left the scene."""
        initial = self.container.input
        if initial is None or self.container.before is None:
            raise RuntimeError("Compaction references require a snapshot")
        self.container.references = capturing.run(
            ReferenceInput(initial.state.characters, initial.state.scene)
        )
        return self

    def materialize(self) -> Output:
        initial, binding = self.container.input, self.container.binding
        before, references = self.container.before, self.container.references
        if initial is None or binding is None or before is None or references is None:
            raise RuntimeError("Compaction request is incomplete")
        occasion = initial.occasion
        automatic = occasion if isinstance(occasion, Automatic) else None
        return PreparationInput(
            initial.state.session_id,
            automatic.turn_number if automatic is not None else None,
            binding,
            before,
            initial.state.narrator_directives,
            references,
            initial.settings.keep_recent,
            automatic.pressure if automatic is not None else None,
            initial.settings.context_max,
            initial.settings.output_tokens,
        )
