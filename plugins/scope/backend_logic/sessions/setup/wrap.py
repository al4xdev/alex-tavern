from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.sessions.setup.contracts import Input, Output, PresetLookup, SetupChangeLog
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Setup(Protocol):
    async def __call__(
        self,
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        presets: PresetLookup,
        log: SetupChangeLog,
    ) -> Output: ...


def wrap(original_run: Setup) -> Setup:
    async def run(
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        presets: PresetLookup,
        log: SetupChangeLog,
    ) -> Output:
        with entered("setup", session_id=initial.session_id, operation_id=None):
            return await original_run(initial, store=store, locks=locks, presets=presets, log=log)

    return run
