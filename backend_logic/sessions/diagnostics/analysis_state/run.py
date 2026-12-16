from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Output
from .pipeline import Pipe


async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> Output:
    """POST /session/{id}/analysis_state (source main.py analysis_state)."""
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store)
    # fmt: off
    return (
        pipe.encode()
            .materialize()
    )
    # fmt: on
