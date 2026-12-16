"""The running operation, carried by a ContextVar through every await of its task.

Only this plugin's wrappers open and refine operations (`entered`, `loaded`, `published`).
The context holds a mutable `Operation` rather than an immutable scope: a refinement made
inside a child task (which runs on a copy of the context) still reaches the operation, and
leaving the outermost `entered` restores whatever was current before it.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.world.characters.contracts import ActorId

from .contracts import OperationKind, OperationScope, ScopeUnavailableError, SlotEmptyError


class Operation:
    """One running operation; identity-hashed so slots can key their values by it."""

    def __init__(
        self, kind: OperationKind, *, session_id: SessionId | None, operation_id: str | None
    ) -> None:
        self.kind = kind
        self.session_id = session_id
        self.operation_id = operation_id
        self.turn_number: int | None = None
        self.viewer: ActorId | None = None
        self.open = True
        self._cleanups: list[Callable[[], None]] = []

    def bind_session(self, session_id: SessionId) -> None:
        """A start learns its session id when it mints it; the first id stays."""
        if self.session_id is None:
            self.session_id = session_id

    def bind_operation_id(self, operation_id: str) -> None:
        """The first minted id stays for the whole operation."""
        if self.operation_id is None:
            self.operation_id = operation_id

    def on_close(self, cleanup: Callable[[], None]) -> None:
        self._cleanups.append(cleanup)

    def close(self) -> None:
        self.open = False
        cleanups, self._cleanups = self._cleanups, []
        for cleanup in cleanups:
            cleanup()


_current: ContextVar[Operation | None] = ContextVar("dev.alex-tavern.scope.operation", default=None)


@contextmanager
def entered(
    kind: OperationKind, *, session_id: SessionId | None, operation_id: str | None
) -> Iterator[Operation]:
    """Run the body as a new operation; afterwards the outer operation (or none) is current.

    Slot values of the operation are dropped when it closes, also on failure. A task that
    outlives the operation still sees it in its copied context, but closed: no scope.
    """
    operation = Operation(kind, session_id=session_id, operation_id=operation_id)
    token = _current.set(operation)
    try:
        yield operation
    finally:
        _current.reset(token)
        operation.close()


def _open() -> Operation | None:
    operation = _current.get()
    return operation if operation is not None and operation.open else None


def loaded(session_id: SessionId, state: SessionState | None) -> None:
    """The operation's first locked load of its own session fixes turn number and viewer."""
    operation = _open()
    if operation is None or state is None or operation.session_id != session_id:
        return
    if operation.turn_number is None:
        operation.turn_number = state.history.current_turn_number + 1
        operation.viewer = state.control.controlled_character_id


def published(state: SessionState) -> None:
    """A publication of the operation's session may change control (setup, undo, start)."""
    operation = _open()
    if operation is None or operation.session_id != state.session_id:
        return
    operation.viewer = state.control.controlled_character_id


def current_or_none() -> OperationScope | None:
    operation = _open()
    if operation is None or operation.session_id is None:
        return None
    return OperationScope(
        operation.session_id,
        operation.turn_number,
        operation.operation_id,
        operation.kind,
        operation.viewer,
    )


def current() -> OperationScope:
    scope = current_or_none()
    if scope is None:
        raise ScopeUnavailableError(
            "no session operation is running here, or a start has not minted its session id"
        )
    return scope


class Slot[T]:
    """A typed value that lives exactly as long as the current operation.

    Create one per purpose at module level of your plugin; values set in one operation
    are invisible to every other operation, nested ones included, and are dropped when the
    operation ends. Slots work from the start of an operation, before a start operation
    has its session id.
    """

    def __init__(self, name: str) -> None:
        self.name = name
        self._values: dict[Operation, T] = {}

    def _operation(self) -> Operation:
        operation = _open()
        if operation is None:
            raise ScopeUnavailableError(f"slot {self.name} is used outside a session operation")
        return operation

    def set(self, value: T) -> None:
        operation = self._operation()
        if operation not in self._values:

            def forget() -> None:
                self._values.pop(operation, None)

            operation.on_close(forget)
        self._values[operation] = value

    def is_set(self) -> bool:
        return self._operation() in self._values

    def get(self) -> T:
        operation = self._operation()
        if operation not in self._values:
            raise SlotEmptyError(f"slot {self.name} holds no value in this operation")
        return self._values[operation]

    def clear(self) -> None:
        self._values.pop(self._operation(), None)
