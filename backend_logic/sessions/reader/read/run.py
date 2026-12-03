from collections.abc import Callable

from backend_logic.presentation.contracts import OutputFilter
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
    output_filter: OutputFilter,
    new_operation_id: Callable[[], str],
) -> ReaderState:
    async with locks.session(initial):
        pipe = Pipe.get(initial).load(store=store).project()
        await pipe.present(output_filter=output_filter, new_operation_id=new_operation_id)
        return pipe.materialize()
