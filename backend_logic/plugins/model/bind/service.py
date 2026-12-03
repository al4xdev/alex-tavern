from collections.abc import Awaitable, Callable

from backend_logic.storage.files import JsonValue

from ..call.run import run as call
from ..contracts import Request
from ..ownership import AccessObserver, Binding


class BoundModel:
    """A typed facade, not a security boundary against trusted Python introspection."""

    def __init__(
        self,
        binding: Binding,
        *,
        observer: AccessObserver,
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        self.__binding = binding
        self.__observer = observer
        self.__sleep = sleep

    async def call_json(self, initial: Request) -> JsonValue:
        return await call(
            initial, binding=self.__binding, observer=self.__observer, sleep=self.__sleep
        )
