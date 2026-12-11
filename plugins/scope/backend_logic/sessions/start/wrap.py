from collections.abc import Callable
from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.sessions.start.contracts import ContractWarningLog, Input, PresetReader
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Start(Protocol):
    async def __call__(
        self,
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        assets: FileStore,
        presets: PresetReader,
        new_session_id: Callable[[], SessionId],
        now: Callable[[], str],
        warning_log: ContractWarningLog | None = None,
    ) -> SessionId: ...


def wrap(original_run: Start) -> Start:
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
        # The session id does not exist before the draft: until it is minted, slots work
        # but `current()` has no session to describe.
        with entered("start", session_id=None, operation_id=None) as operation:

            def minted() -> SessionId:
                session_id = new_session_id()
                operation.bind_session(session_id)
                return session_id

            return await original_run(
                initial,
                store=store,
                locks=locks,
                assets=assets,
                presets=presets,
                new_session_id=minted,
                now=now,
                warning_log=warning_log,
            )

    return run
