from copy import deepcopy
from typing import Self

from backend_logic.roles.historian.summary.contracts import ModelCall
from backend_logic.storage.files import FileStore

from ...errors import SessionNotFoundError
from ...publish.contracts import PublicationError, Write
from ...state.load import run as loading
from ..complete import run as completing
from ..complete.contracts import AfterCommit, CompactLog
from ..complete.contracts import Input as CompleteInput
from ..contracts import Clock
from ..prepare.assemble.contracts import HistoryEncoder
from ..prepare.preparation import run as preparing
from ..prepare.preparation.contracts import BeforeCommit, Prepared
from ..prepare.progress.contracts import Sink
from ..prepare.progress.emitter import Emitter
from ..prepare.request import run as requesting
from ..prepare.request.contracts import Input as RequestInput
from ..prepare.request.contracts import Manual
from .container import Container
from .contracts import Input, Output
from .publish import run as publishing
from .publish.contracts import Input as PublishInput


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    @property
    def skipped(self) -> bool:
        return self.container.stage == "skipped"

    def load(self, *, store: FileStore) -> Self:
        """Under the caller's session lock; an unknown session emits no event at all."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Manual compaction requires empty stage and input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.state = state
        self.container.stage = "loaded"
        return self

    def request(self, *, store: FileStore, clock: Clock, sink: Sink | None) -> Self:
        """Next checkpoint id from the backups listing, and the emitter numbered by it."""
        initial, state = self.container.input, self.container.state
        if self.container.stage != "loaded" or initial is None or state is None:
            raise RuntimeError("Compaction request requires a loaded session")
        directory = store.path(f"sessions/{state.session_id}/backups")
        names = (
            tuple(sorted(item.name for item in directory.iterdir() if item.is_file()))
            if directory.is_dir()
            else ()
        )
        request = requesting.run(RequestInput(state, names, Manual(), clock(), initial.settings))
        self.container.request = request
        self.container.emitter = Emitter(request.binding.checkpoint_id, sink)
        self.container.stage = "requested"
        return self

    async def prepare(
        self, *, call: ModelCall, before_commit: BeforeCommit, encode: HistoryEncoder
    ) -> Self:
        request, emitter = self.container.request, self.container.emitter
        if self.container.stage != "requested" or request is None or emitter is None:
            raise RuntimeError("Compaction preparation requires a request")
        preparation = await preparing.run(
            request, call=call, before_commit=before_commit, encode=encode, emitter=emitter
        )
        self.container.preparation = preparation
        if isinstance(preparation, Prepared):
            self.container.stage = "prepared"
        else:
            self.container.output = preparation
            self.container.stage = "skipped"
        return self

    def adopt(self) -> Self:
        """A detached candidate: the prepared subset on a copy, one revision advance."""
        state, preparation = self.container.state, self.container.preparation
        if (
            self.container.stage != "prepared"
            or state is None
            or not isinstance(preparation, Prepared)
        ):
            raise RuntimeError("Adoption requires a prepared compaction")
        compacted = preparation.assembled.state
        if compacted.entry.committed_revision != state.revision + 1:
            raise ValueError("Prepared compaction belongs to another revision")
        candidate = deepcopy(state)
        candidate.history = deepcopy(compacted.history)
        candidate.story_summary = compacted.story_summary
        candidate.plugin_state = deepcopy(compacted.plugin_state)
        candidate.compaction_stack = [*candidate.compaction_stack, compacted.entry]
        candidate.revision = state.revision + 1
        self.container.candidate = candidate
        self.container.stage = "adopted"
        return self

    def publish(self, *, store: FileStore) -> Self:
        """Source `_publish_manual_compaction`: any failure here is reported as `failed`."""
        state, candidate = self.container.state, self.container.candidate
        preparation, emitter = self.container.preparation, self.container.emitter
        if (
            self.container.stage != "adopted"
            or state is None
            or candidate is None
            or not isinstance(preparation, Prepared)
            or emitter is None
        ):
            raise RuntimeError("Manual publication requires an adopted candidate")

        def announce(write: Write) -> None:
            emitter.emit(
                "checkpointing" if write == "checkpoint" else "committing",
                preparation.completed_units,
                preparation.total_units,
            )

        try:
            self.container.publication = publishing.run(
                PublishInput(candidate, state.revision, preparation.assembled.state.checkpoint),
                store=store,
                announce=announce,
            )
        except BaseException as error:
            # The event keeps the Source's type name (FileExistsError, OSError, ...) rather
            # than the receipt wrapper; the wrapper and its report still propagate.
            cause = error.__cause__ if isinstance(error, PublicationError) else None
            emitter.emit(
                "failed",
                preparation.completed_units,
                preparation.total_units,
                error=cause if cause is not None else error,
            )
            raise
        self.container.stage = "published"
        return self

    async def complete(self, *, log: CompactLog, after_commit: AfterCommit) -> Self:
        publication, preparation = self.container.publication, self.container.preparation
        emitter = self.container.emitter
        if (
            self.container.stage != "published"
            or publication is None
            or not isinstance(preparation, Prepared)
            or emitter is None
        ):
            raise RuntimeError("Completion requires a published compaction")
        self.container.output = await completing.run(
            CompleteInput(
                publication.state,
                preparation.assembled.result,
                preparation.assembled.state.checkpoint.max_turn_number,
                preparation.completed_units,
                preparation.total_units,
            ),
            log=log,
            after_commit=after_commit,
            emitter=emitter,
        )
        self.container.stage = "completed"
        return self

    def materialize(self) -> Output:
        if self.container.stage not in ("skipped", "completed") or self.container.output is None:
            raise RuntimeError("Manual compaction has not finished")
        return self.container.output
