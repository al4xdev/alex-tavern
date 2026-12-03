import asyncio
from collections.abc import Awaitable, Callable

from ..contracts import Model
from ..ownership import AccessObserver, Binding
from .pipeline import Pipe


def run(
    initial: Binding,
    *,
    observer: AccessObserver,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Model:
    # fmt: off
    return (
        Pipe.get(initial)
            .retain_scope()
                .bind_service(observer=observer, sleep=sleep)
                    .materialize()
    )
    # fmt: on
