from collections.abc import Callable

from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..state.contracts import SessionId
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    new_session_id: Callable[[], SessionId],
) -> SessionId | None:
    """Source `fork_session` (store/sessions.py 205..217): returns None if missing."""
    async with locks.session(initial.session_id):
        # fmt: off
        return (
            Pipe
                .get(initial)
                    .load(store=store)
                        .copy_checkpoints(store=store, new_session_id=new_session_id)
                            .publish_state(store=store)
                                .materialize()
        )
        # fmt: on
