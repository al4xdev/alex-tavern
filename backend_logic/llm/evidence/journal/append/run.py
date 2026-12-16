from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import RecordedAt, journal_lock
from .contracts import Input, Receipt
from .pipeline import Pipe


async def run(
    initial: Input, *, store: FileStore, locks: LockRegistry, recorded_at: RecordedAt
) -> Receipt:
    """Append one sanitized record. The caller may hold the SESSION lock, never this one.

    Encoding happens before waiting so a serialization failure has no file effect.
    """
    pipe = Pipe.get(initial).encode(recorded_at=recorded_at())
    async with journal_lock(locks, initial.session_id):
        return pipe.append(store=store).materialize()
