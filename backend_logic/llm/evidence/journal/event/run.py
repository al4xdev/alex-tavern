from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import RecordedAt, journal_lock
from .contracts import Event, JournalBusyError, Receipt
from .pipeline import Pipe


def run(
    initial: Event, *, store: FileStore, locks: LockRegistry, recorded_at: RecordedAt
) -> Receipt:
    """Append one owner_private event line SYNCHRONOUSLY (the producer ports are sync).

    Precondition: the producer's operation holds the session lock (or is creating the
    session). Journal critical sections never await except delete, which needs that
    session lock, so in one event loop a write without awaiting journal_lock cannot
    interleave with a reader or another append. A held journal lock here is a broken
    precondition and fails loudly instead of tearing a line.
    """
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .project(recorded_at=recorded_at())
            .serialize()
    )
    # fmt: on
    if journal_lock(locks, initial.session_id).locked():
        raise JournalBusyError()
    return pipe.append(store=store).materialize()
