from backend_logic.llm.evidence.journal.contracts import journal_lock
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input
from .pipeline import Pipe


async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> bool:
    """Source `delete_session` (store/sessions.py 135..142).

    The session directory owns state, checkpoints AND the evidence journal
    (sessions/{id}/debug.jsonl), so one removal deletes them together. Lock order is
    session, then journal: delete waits for active operations and for any evidence
    append/read in progress, so no append can recreate the file mid-removal.
    """
    async with locks.session(initial.session_id), journal_lock(locks, initial.session_id):
        return Pipe.get(initial).remove(store=store).materialize()
