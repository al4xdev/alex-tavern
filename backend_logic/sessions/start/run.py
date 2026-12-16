from collections.abc import Callable

from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..state.contracts import SessionId
from .contracts import ContractWarningLog, Input, PresetReader
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    assets: FileStore,
    presets: PresetReader,
    new_session_id: Callable[[], SessionId],
    now: Callable[[], str],
    warning_log: ContractWarningLog | None = None,
) -> SessionId:
    """Source route `main.start_session` (507..611), then `Runner.start_session` (621..783)."""
    pipe = Pipe.get(initial)
    await pipe.resolve_request(store=store, locks=locks, assets=assets, presets=presets)
    await pipe.resolve_and_draft(
        assets=assets,
        presets=presets,
        new_session_id=new_session_id,
        now=now,
    )
    await pipe.settle_candidate()
    pipe.admit_and_publish(store=store)
    await pipe.observe_commit()
    return pipe.warn(warning_log=warning_log).materialize()
