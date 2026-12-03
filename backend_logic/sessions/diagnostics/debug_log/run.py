from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Output
from .pipeline import Pipe


async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> Output:
    """GET /session/{id}/debug_log: bounded journal tail of an EXISTING session.

    Session lock (then the journal's own lock) so delete cannot interleave.
    """
    pipe = Pipe.get(initial)
    async with locks.session(initial.session_id):
        pipe.require_session(store=store)
        await pipe.read(store=store, locks=locks)
    return pipe.materialize()
