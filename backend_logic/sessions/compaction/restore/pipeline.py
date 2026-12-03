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
from .container import Container, Stage
from .contracts import (
    AfterCommit,
    AfterCommitContext,
    ConflictContext,
    ConflictResolvers,
    Input,
    NotRestored,
    Output,
    Restored,
    RestoreLog,
    RestoreRecord,
)
from .plugin_delta import run as inverting
from .plugin_delta.contracts import Input as InvertInput

NO_CHECKPOINT = "No compaction checkpoint found."
UNRESOLVED = "Plugin state changed after compaction; undo requires a resolver."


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

    def invert_plugins(self) -> Self:
        self._require("history")
        state, checkpoint = self.container.state, self.container.checkpoint
        if state is None or checkpoint is None:
            raise RuntimeError("Plugin inversion requires the checkpoint")
        inverted = inverting.run(InvertInput(state.plugin_state, checkpoint.plugin_state_delta))
        self.container.plugins = inverted.restored
        self.container.conflicts = inverted.conflicts
        self.container.stage = "plugins"
        return self

    async def resolve_conflicts(self, *, resolvers: ConflictResolvers) -> Self:
        """Each owning plugin settles its whole namespace; one unowned conflict refuses."""
        self._require("plugins")
        state, entry = self.container.state, self.container.entry
        plugins, conflicts = self.container.plugins, self.container.conflicts
        if state is None or entry is None or plugins is None or conflicts is None:
            raise RuntimeError("Conflict resolution requires the inverted documents")
        unresolved: list[str] = []
        for plugin_id, paths in conflicts.items():
            if not resolvers.owns(plugin_id):
                unresolved.append(plugin_id)
                continue
            current = deepcopy(state.plugin_state.by_plugin.get(plugin_id))
            resolved = await resolvers.resolve(
                plugin_id, current, ConflictContext(list(paths), entry.checkpoint_id)
            )
            if resolved is None:
                plugins.by_plugin.pop(plugin_id, None)
            else:
                plugins.by_plugin[plugin_id] = resolved
        if unresolved:
            return self.settle(
                NotRestored(UNRESOLVED, len(state.compaction_stack), tuple(sorted(unresolved)))
            )
        self.container.stage = "staged"
        return self

    def stage_candidate(self) -> Self:
        self._require("staged")
        state, history = self.container.state, self.container.history
        plugins = self.container.plugins
        if state is None or history is None or plugins is None:
            raise RuntimeError("Candidate requires the restored history and plugins")
        candidate = deepcopy(state)
        candidate.history = history.history
        candidate.story_summary = history.story_summary
        candidate.plugin_state = plugins
        candidate.compaction_stack = candidate.compaction_stack[:-1]
        candidate.revision = state.revision + 1
        self.container.candidate = candidate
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

    async def after_commit(self, *, store: FileStore, after_commit: AfterCommit) -> Self:
        state, output = self.container.state, self.container.output
        if self.container.stage != "published" or not self.container.recorded:
            raise RuntimeError("After-commit requires a logged publication")
        if state is None or not isinstance(output, Restored):
            raise RuntimeError("After-commit requires a restored outcome")
        reloaded = loading.run(state.session_id, store=store).state
        if reloaded is None:
            raise RuntimeError("Restored session vanished before after-commit")
        await after_commit(AfterCommitContext(reloaded, output))
        return self

    def materialize(self) -> Output:
        if self.container.output is None or not self.container.recorded:
            raise RuntimeError("Compaction restore has not finished")
        return self.container.output
