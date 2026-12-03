from backend_logic.llm.evidence.journal.contracts import Page
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input
from .pipeline import Pipe


async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> Page:
    """POST /session/{id}/analysis_debug: complete evidence page under session+journal locks.

    Source main.py analysis_debug. Corrupt complete lines fail (JournalCorruptError).
    """
    pipe = Pipe.get(initial)
    async with locks.session(initial.session_id):
        pipe.require_session(store=store)
        await pipe.read(store=store, locks=locks)
    return pipe.materialize()
