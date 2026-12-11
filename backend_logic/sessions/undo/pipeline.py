from copy import deepcopy
from typing import Self

from backend_logic.conversation.contracts import BoundaryError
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
from .candidate import run as settling_candidate
from .committed import run as observing_commit
from .container import Container, Stage
from .contracts import Input, NothingToUndo, Output, UndoLog, Undone, UndoRecord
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
        self.container.candidate = draft.candidate
        self.container.stage = "prepared"
        return self

    async def settle_candidate(self) -> Self:
        """The pre-commit seam, at the base revision; admission follows."""
        self._require("prepared")
        candidate = self.container.candidate
        if candidate is None:
            raise RuntimeError("Undo candidate requires a prepared draft")
        self.container.candidate = await settling_candidate.run(candidate)
        self.container.stage = "candidate"
        return self

    def admit(self) -> Self:
        """One revision advance, then full load-path admission plus scene presence.

        Source ran only validate_durable_state here, so a snapshot lacking the controlled
        character still committed (S23 case 15). D enforces full domain and presence
        admission before any write so an undo cannot publish an unloadable or unowned scene.
        """
        self._require("candidate")
        state, candidate = self.container.state, self.container.candidate
        if state is None or candidate is None:
            raise RuntimeError("Undo admission requires a prepared candidate")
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

    async def observe_commit(self) -> Self:
        """The post-commit seam, before the log (Source order); never replayed."""
        self._require("published")
        candidate = self.container.candidate
        if candidate is None:
            raise RuntimeError("Undo observation requires a publication")
        try:
            # A detached copy: the seam's changes are never saved or presented.
            await observing_commit.run(deepcopy(candidate))
        except BaseException as error:
            error.add_note("Undo already committed; do not repeat it")
            raise
        self.container.stage = "observed"
        return self

    def record(self, *, log: UndoLog) -> Self:
        """The undo log, after the state is durable and still under the lock."""
        self._require("observed")
        candidate, draft = self.container.candidate, self.container.draft
        if candidate is None or draft is None:
            raise RuntimeError("Undo log requires a publication")
        log.record(
            UndoRecord(candidate.session_id, draft.removed_turn_number, draft.removed_records)
        )
        return self

    async def present(self) -> Self:
        """The presented state of what was published, still under the same lock (the
        separately locking reader/read must not be called: the lock is not reentrant)."""
        self._require("observed")
        candidate = self.container.candidate
        if candidate is None:
            raise RuntimeError("Undo presentation requires a publication")
        projected = projecting.run(
            ProjectionInput(candidate, candidate.control.controlled_character_id)
        )
        try:
            presented = await presenting.run(projected)
        except Exception as error:
            raise BoundaryError("output", "state", operation_id=None, committed=False) from error
        self.container.output = Undone(presented, candidate.revision)
        self.container.stage = "settled"
        return self

    def materialize(self) -> Output:
        if not self.settled or self.container.output is None:
            raise RuntimeError("Undo has not finished")
        return self.container.output
