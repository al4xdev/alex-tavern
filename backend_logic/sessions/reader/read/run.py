from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ...state.contracts import SessionId
from ..contracts import ReaderState
from .pipeline import Pipe


async def run(
    initial: SessionId,
    *,
    store: FileStore,
    locks: LockRegistry,
) -> ReaderState:
    async with locks.session(initial):
        pipe = Pipe.get(initial).load(store=store).project()
        await pipe.present()
        return pipe.materialize()
