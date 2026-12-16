from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ...contracts import JournalLine, journal_lock
from .contracts import Input
from .pipeline import Pipe


async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> tuple[JournalLine, ...]:
    """Bounded newest-last snapshot excluding any in-progress append."""
    pipe = Pipe.get(initial)
    async with journal_lock(locks, initial.session_id):
        pipe.read_window(store=store)
    # fmt: off
    return (
        pipe.decode()
            .materialize()
    )
    # fmt: on
