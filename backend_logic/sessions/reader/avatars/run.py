from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Portrait
from .pipeline import Pipe


async def run(
    initial: Input, *, store: FileStore, assets: FileStore, locks: LockRegistry
) -> tuple[Portrait, ...]:
    """Eligibility is rechecked on every request, under the session lock (source)."""
    async with locks.session(initial.session_id):
        # fmt: off
        pipe = (
            Pipe.get(initial)
                .load(store=store)
                    .select_eligible()
        )
        # fmt: on
        await pipe.read_portraits(store=store, assets=assets, locks=locks)
        return pipe.materialize()
