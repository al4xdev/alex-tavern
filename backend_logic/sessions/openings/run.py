from collections.abc import Callable

from backend_logic.roles.director.openings.contracts import ModelCall
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..presentation.contracts import OpeningSuggestionsPayload
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    call: ModelCall,
    new_operation_id: Callable[[], str],
) -> OpeningSuggestionsPayload:
    """Source `Runner.suggest_openings` (runner.py 3308..3330)."""
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load_and_check(store=store)
        await pipe.generate(call=call)
        await pipe.present(store=store, new_operation_id=new_operation_id)
        return pipe.materialize()
