from collections.abc import Callable
from copy import deepcopy
from typing import Self

from backend_logic.presentation.contracts import OutputContext, OutputFilter
from backend_logic.storage.files import FileStore
from backend_logic.world.scene.presence import run as presence_admitting
from backend_logic.world.scene.presence.contracts import Input as PresenceInput

from ..compaction.checkpoint.wire import decode_checkpoint
from ..errors import SessionNotFoundError
from ..publish import run as publishing
from ..publish.contracts import Input as PublishInput
from ..reader.present import run as presenting
from ..reader.project import run as projecting
from ..reader.project.contracts import Input as ProjectionInput
from ..state.admit import run as admission
from ..state.admit.contracts import Input as AdmitInput
from ..state.load import run as loading
from .container import Container, Stage
from .contracts import (
    AfterCommit,
    AfterCommitContext,
    BeforeCommit,
    Input,
    NothingToUndo,
    Output,
    UndoContext,
    UndoLog,
    Undone,
    UndoRecord,
)
from .prepare import run as preparing
from .prepare.contracts import Input as PrepareInput
from .prepare.contracts import NoUndo


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    @property
    def settled(self) -> bool:
        return self.container.stage == "settled"

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Undo step requires stage {stage}")

    def load(self, *, store: FileStore) -> Self:
        """Under the caller's session lock; an unknown session is never logged."""
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Undo requires input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.state = state
        self.container.stage = "loaded"
        return self

    def read_checkpoint(self, *, store: FileStore) -> Self:
        """Read the owned automatic checkpoint ONLY when the stack top really is it.

        Source runner3197-3206 checked the stack top and its ownership before touching the
        file, so a binding to a non-top or foreign entry fails with the binding error and
        not a missing-file error. `prepare` repeats those checks on what it receives.
        """
        self._require("loaded")
        state = self.container.state
        if state is None:
            raise RuntimeError("Undo checkpoint read requires a loaded state")
        inputs, stack = state.history.inputs, state.compaction_stack
        binding = inputs[-1].automatic_compaction_checkpoint_id if inputs else None
        if (
            binding is not None
            and stack
            and stack[-1].checkpoint_id == binding
            and stack[-1].trigger == "automatic"
            and stack[-1].max_turn_number + 1 == inputs[-1].turn_number
        ):
            document = store.read_json(
                f"sessions/{state.session_id}/backups/compaction.{binding}.json"
            )
            self.container.checkpoint = decode_checkpoint(document, "checkpoint")
        self.container.stage = "read"
        return self

    def prepare(self) -> Self:
        self._require("read")
        state = self.container.state
        if state is None:
            raise RuntimeError("Undo preparation requires a loaded state")
        draft = preparing.run(PrepareInput(state, self.container.checkpoint))
        if isinstance(draft, NoUndo):
            self.container.output = NothingToUndo()
            self.container.stage = "settled"
            return self
        self.container.draft = draft
        self.container.context = UndoContext(draft.removed_turn_number, draft.removed_records)
        self.container.stage = "prepared"
        return self

    async def before_commit(self, *, hook: BeforeCommit) -> Self:
        self._require("prepared")
        draft, context = self.container.draft, self.container.context
        if draft is None or context is None:
            raise RuntimeError("Undo hook requires a prepared draft")
        self.container.candidate = await hook(deepcopy(draft.candidate), context)
        self.container.stage = "hooked"
        return self

    def admit(self) -> Self:
        """One revision advance, then full load-path admission plus scene presence.

        Source ran only validate_durable_state here, so a snapshot lacking the controlled
        character still committed (S23 case 15). D enforces full domain and presence
        admission before any write so an undo cannot publish an unloadable or unowned scene.
        """
        self._require("hooked")
        state, candidate = self.container.state, self.container.candidate
        if state is None or candidate is None:
            raise RuntimeError("Undo admission requires a hooked candidate")
        if candidate.session_id != state.session_id or candidate.revision != state.revision:
            raise ValueError("Undo hook cannot change the session identity or revision")
        candidate.revision = state.revision + 1
        admission.run(AdmitInput(candidate))
        presence_admitting.run(
            PresenceInput(
                [str(item) for item in candidate.scene.present_characters],
                tuple(candidate.characters),
                candidate.control.controlled_character_id,
            )
        )
        self.container.stage = "admitted"
        return self

    def publish(self, *, store: FileStore) -> Self:
        """State only; an owned automatic checkpoint stays on disk as immutable evidence."""
        self._require("admitted")
        candidate = self.container.candidate
        if candidate is None:
            raise RuntimeError("Undo publication requires an admitted candidate")
        publishing.run(PublishInput(candidate, None), store=store)
        self.container.stage = "published"
        return self

    async def after_commit(self, *, hook: AfterCommit, log: UndoLog) -> Self:
        """Source order: after-commit action, THEN the undo log."""
        self._require("published")
        candidate, context = self.container.candidate, self.container.context
        if candidate is None or context is None:
            raise RuntimeError("Undo after-commit requires a publication")
        await hook(AfterCommitContext(deepcopy(candidate), context.turn_number, context.removed))
        log.record(UndoRecord(candidate.session_id, context.turn_number, context.removed))
        return self

    async def present(
        self, *, output_filter: OutputFilter, new_operation_id: Callable[[], str]
    ) -> Self:
        """The presented state of what was published, still under the same lock (the
        separately locking reader/read must not be called: the lock is not reentrant)."""
        self._require("published")
        candidate = self.container.candidate
        if candidate is None:
            raise RuntimeError("Undo presentation requires a publication")
        projected = projecting.run(
            ProjectionInput(candidate, candidate.control.controlled_character_id)
        )
        presented = await presenting.run(
            projected,
            output_filter=output_filter,
            context=OutputContext(
                candidate, max(1, candidate.history.current_turn_number), new_operation_id()
            ),
        )
        self.container.output = Undone(presented, candidate.revision)
        self.container.stage = "settled"
        return self

    def materialize(self) -> Output:
        if not self.settled or self.container.output is None:
            raise RuntimeError("Undo has not finished")
        return self.container.output
