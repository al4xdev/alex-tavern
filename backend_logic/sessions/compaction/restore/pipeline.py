from copy import deepcopy
from typing import Self

from backend_logic.storage.files import FileStore

from ...errors import SessionNotFoundError
from ...publish import run as publishing
from ...publish.contracts import Input as PublishInput
from ...state.load import run as loading
from ..checkpoint.wire import decode_checkpoint
from ..history.restore import run as restoring
from ..history.restore.contracts import Input as HistoryInput
from .committed import run as observing_commit
from .container import Container, Stage
from .contracts import Input, NotRestored, Output, Restored, RestoreLog, RestoreRecord

NO_CHECKPOINT = "No compaction checkpoint found."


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
            raise RuntimeError(f"Compaction restore step requires stage {stage}")

    def settle(self, output: Output) -> Self:
        """Any stage before publication may end here; nothing is written afterwards."""
        if self.container.stage in ("published", "settled"):
            raise RuntimeError("Compaction restore already settled")
        self.container.output = output
        self.container.stage = "settled"
        return self

    def load(self, *, store: FileStore) -> Self:
        """Under the caller's session lock; an unknown session is not logged (Source)."""
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Compaction restore requires input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.state = state
        self.container.stage = "loaded"
        return self

    def select(self) -> Self:
        self._require("loaded")
        state = self.container.state
        if state is None:
            raise RuntimeError("Compaction restore requires a loaded state")
        if not state.compaction_stack:
            return self.settle(NotRestored(NO_CHECKPOINT, 0))
        self.container.entry = state.compaction_stack[-1]
        self.container.stage = "selected"
        return self

    def read_checkpoint(self, *, store: FileStore) -> Self:
        """A missing file is an OSError, a malformed one a ValueError: both refuse."""
        self._require("selected")
        state, entry = self.container.state, self.container.entry
        if state is None or entry is None:
            raise RuntimeError("Checkpoint read requires the selected entry")
        document = store.read_json(
            f"sessions/{state.session_id}/backups/compaction.{entry.checkpoint_id}.json"
        )
        self.container.checkpoint = decode_checkpoint(document, "checkpoint")
        self.container.stage = "read"
        return self

    def restore_history(self) -> Self:
        self._require("read")
        state, entry, checkpoint = (
            self.container.state,
            self.container.entry,
            self.container.checkpoint,
        )
        if state is None or entry is None or checkpoint is None:
            raise RuntimeError("History restore requires the admitted checkpoint")
        stack = state.compaction_stack
        parent = stack[-2].checkpoint_id if len(stack) > 1 else None
        self.container.history = restoring.run(
            HistoryInput(state.history, state.story_summary, checkpoint, entry, parent)
        )
        self.container.stage = "history"
        return self

    def stage_candidate(self) -> Self:
        self._require("history")
        state, history = self.container.state, self.container.history
        if state is None or history is None:
            raise RuntimeError("Candidate requires the restored history")
        candidate = deepcopy(state)
        candidate.history = history.history
        candidate.story_summary = history.story_summary
        candidate.compaction_stack = candidate.compaction_stack[:-1]
        candidate.revision = state.revision + 1
        self.container.candidate = candidate
        self.container.stage = "staged"
        return self

    def publish(self, *, store: FileStore) -> Self:
        """State only: the checkpoint stays on disk, immutable, as in the Source."""
        self._require("staged")
        candidate, history, entry = (
            self.container.candidate,
            self.container.history,
            self.container.entry,
        )
        if candidate is None or history is None or entry is None:
            raise RuntimeError("Publication requires a staged candidate")
        publishing.run(PublishInput(candidate, None), store=store)
        self.container.output = Restored(
            entry.checkpoint_id,
            history.restored_records,
            sum(len(item.records) for item in candidate.history.inputs),
            history.preserved_through_turn,
            len(candidate.compaction_stack),
        )
        self.container.stage = "published"
        return self

    def record(self, *, log: RestoreLog) -> Self:
        """Both outcomes are logged once, with the turn of the state as it was loaded."""
        state, output = self.container.state, self.container.output
        if state is None or output is None or self.container.recorded:
            raise RuntimeError("Restore log requires one settled outcome")
        log.record(
            RestoreRecord(
                state.session_id,
                isinstance(output, Restored),
                output.reason if isinstance(output, NotRestored) else "",
                state.history.current_turn_number,
            )
        )
        self.container.recorded = True
        return self

    async def observe_commit(self) -> Self:
        """The post-commit seam of a restore that happened, after its log; never replayed."""
        self._require("published")
        candidate, output = self.container.candidate, self.container.output
        if candidate is None or not isinstance(output, Restored) or not self.container.recorded:
            raise RuntimeError("Restore observation requires a logged publication")
        try:
            # A detached copy: the seam's changes are never saved.
            await observing_commit.run(deepcopy(candidate), result=output)
        except BaseException as error:
            error.add_note("Compaction restore already committed; do not repeat it")
            raise
        self.container.stage = "observed"
        return self

    def materialize(self) -> Output:
        if self.container.output is None or not self.container.recorded:
            raise RuntimeError("Compaction restore has not finished")
        return self.container.output
