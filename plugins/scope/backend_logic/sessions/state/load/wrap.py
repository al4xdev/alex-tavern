from typing import Protocol

from backend_logic.extensions.scope.operation import loaded

from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.load.contracts import Output
from backend_logic.storage.files import FileStore


class Load(Protocol):
    def __call__(self, initial: SessionId, *, store: FileStore) -> Output: ...


def wrap(original_run: Load) -> Load:
    def run(initial: SessionId, *, store: FileStore) -> Output:
        # Every caller holds the session lock: what this load sees is the operation's own
        # starting point (turn number, controlled character). Outside an operation: no-op.
        output = original_run(initial, store=store)
        loaded(initial, output.state)
        return output

    return run
