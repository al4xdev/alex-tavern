from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..history import InputRecord
from .contracts import Input
from .pipeline import Pipe


async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> list[InputRecord]:
    """Source `Runner.get_history` (runner.py 3153-3159): returns [] when session is absent."""
    async with locks.session(initial.session_id):
        return Pipe.get(initial).read_slice(store=store).materialize()
