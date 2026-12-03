"""Real EvidenceFactory/Sink pair bound to ONE runtime's FileStore and LockRegistry."""

from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import SanitizedRecord, Sink
from .append.contracts import Input as AppendInput
from .append.run import run as append_record
from .contracts import RecordedAt


class JournalSink:
    """Implements evidence.contracts.Sink. Holds borrowed runtime resources only.

    No background writer, buffer or independently closable handle: every append opens
    and closes its own descriptor under journal_lock. Failures propagate unchanged to
    the logical call, which owns EvidenceError semantics.
    """

    def __init__(self, *, store: FileStore, locks: LockRegistry, recorded_at: RecordedAt) -> None:
        self._store = store
        self._locks = locks
        self._recorded_at = recorded_at

    async def append(self, session_id: SessionId, record: SanitizedRecord) -> None:
        await append_record(
            AppendInput(session_id, record),
            store=self._store,
            locks=self._locks,
            recorded_at=self._recorded_at,
        )


class JournalFactory:
    """runtime.application EvidenceFactory: bind performs no I/O and allocates no lock."""

    def __init__(self, *, recorded_at: RecordedAt) -> None:
        self._recorded_at = recorded_at

    def bind(self, *, store: FileStore, locks: LockRegistry) -> Sink:
        return JournalSink(store=store, locks=locks, recorded_at=self._recorded_at)
