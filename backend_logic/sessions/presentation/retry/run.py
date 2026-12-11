from collections.abc import Callable

from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import RetainablePayload
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    new_operation_id: Callable[[], str],
) -> RetainablePayload:
    """Source `Runner.retry_presentation` (runner.py 3098-3124), under one session lock."""
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load_session(store=store).verify_retained(store=store)
        await pipe.present(store=store, new_operation_id=new_operation_id)
        return pipe.materialize()
