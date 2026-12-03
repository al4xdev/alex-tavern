from collections.abc import Callable

from backend_logic.presentation.contracts import OutputFilter
from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.sessions.presentation.contracts import SuggestionsPayload
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, SuggestionsOutputHook
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    call: ModelCall,
    output_filter: OutputFilter,
    new_operation_id: Callable[[], str],
    suggestions_output_hook: SuggestionsOutputHook | None = None,
) -> SuggestionsPayload:
    """Source `Runner.suggest_actions` (runner.py 3266..3307)."""
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store)
        await pipe.generate(call=call)
        await pipe.filter_output(hook=suggestions_output_hook)
        await pipe.present(
            store=store,
            output_filter=output_filter,
            new_operation_id=new_operation_id,
        )
        return pipe.materialize()
