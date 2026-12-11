from collections.abc import Callable

from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.sessions.presentation.contracts import SuggestionsPayload
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    call: ModelCall,
    new_operation_id: Callable[[], str],
) -> SuggestionsPayload:
    """Source `Runner.suggest_actions` (runner.py 3266..3307)."""
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store)
        await pipe.generate(call=call)
        await pipe.present(store=store, new_operation_id=new_operation_id)
        return pipe.materialize()
