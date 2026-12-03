from backend_logic.roles.historian.summary.contracts import ModelCall
from backend_logic.storage.files import FileStore

from ....state.contracts import SessionState
from ...contracts import Clock
from ...prepare.assemble.contracts import HistoryEncoder
from ...prepare.preparation import run as preparing
from ...prepare.preparation.contracts import BeforeCommit
from ...prepare.progress.emitter import Emitter
from ...prepare.request import run as requesting
from ...prepare.request.contracts import Automatic, Settings
from ...prepare.request.contracts import Input as RequestInput
from ...prepare.retention.contracts import Pressure
from ..gate.contracts import Preparation, PrepareRequest


class SessionPreparer:
    """Implements `gate.contracts.Preparer` (Source runner.py 1672-1679).

    `state` is the turn's pre-input session, loaded under the lock the turn still holds; it
    is only read. The automatic path has no progress sink (the Source passed none), so the
    emitter stays silent. Publication and completion belong to the turn (2842-2843).
    """

    def __init__(
        self,
        state: SessionState,
        settings: Settings,
        *,
        store: FileStore,
        call: ModelCall,
        before_commit: BeforeCommit,
        encode: HistoryEncoder,
        clock: Clock,
    ) -> None:
        self.state = state
        self.settings = settings
        self.store = store
        self.call = call
        self.before_commit = before_commit
        self.encode = encode
        self.clock = clock

    async def prepare(self, request: PrepareRequest) -> Preparation:
        directory = self.store.path(f"sessions/{self.state.session_id}/backups")
        names = (
            tuple(sorted(item.name for item in directory.iterdir() if item.is_file()))
            if directory.is_dir()
            else ()
        )
        initial = requesting.run(
            RequestInput(
                self.state,
                names,
                Automatic(
                    request.turn_number, Pressure(request.estimated_context, request.threshold)
                ),
                self.clock(),
                self.settings,
            )
        )
        return await preparing.run(
            initial,
            call=self.call,
            before_commit=self.before_commit,
            encode=self.encode,
            emitter=Emitter(initial.binding.checkpoint_id, None),
        )
