import asyncio
from collections.abc import Awaitable, Callable

from backend_logic.llm.call.contracts import Output

from ..application.contracts import ModelBinding
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    binding: ModelBinding,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Output:
    pipe = Pipe.get(initial, binding=binding).prepare()
    await pipe.execute(sleep=sleep)
    return pipe.materialize()
