from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import StoredAvatar
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input, *, store: FileStore, assets: FileStore, locks: LockRegistry
) -> StoredAvatar:
    pipe = Pipe.get(initial).validate_name(max_length=64)
    if pipe.container.name is None:
        raise RuntimeError("avatar read requires normalized name before locking")
    async with locks.named("preset", pipe.container.name):
        pipe.read_user(store=store)
        if pipe.container.user_read is None:
            raise RuntimeError("avatar read requires completed user lookup")
        if pipe.container.user_read.record is None:
            pipe.read_builtin(assets=assets)
        # fmt: off
        return (
            pipe
                .select_avatar()
                    .materialize()
        )
        # fmt: on
