import asyncio
from collections.abc import Awaitable, Callable

from backend_logic.storage.files import JsonValue

from ..contracts import Request
from ..ownership import AccessObserver, Binding
from .pipeline import Pipe


async def run(
    initial: Request,
    *,
    binding: Binding,
    observer: AccessObserver,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> JsonValue:
    pipe = Pipe.get(initial, binding=binding)
    pipe.admit_scope_and_shape().record_access(observer=observer)
    pipe.decode_payloads().prepare_model()
    await pipe.execute(sleep=sleep)
    return pipe.materialize()
