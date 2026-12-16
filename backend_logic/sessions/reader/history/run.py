from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import ReaderHistory
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
) -> list[ReaderHistory]:
    """Source `Runner.get_presented_history` (runner.py 3138-3146), under one lock."""
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store).project()
        await pipe.present()
        return pipe.materialize()
