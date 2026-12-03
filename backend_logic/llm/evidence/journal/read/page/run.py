from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ...contracts import Page, journal_lock
from .contracts import Input
from .pipeline import Pipe


async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> Page:
    """Append-only prefix page; next_offset is None only when the end was reached."""
    pipe = Pipe.get(initial)
    async with journal_lock(locks, initial.session_id):
        return pipe.read_page(store=store).materialize()
