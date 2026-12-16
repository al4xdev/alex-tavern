import asyncio
import math
from collections.abc import Awaitable, Callable

import httpx

from backend_logic.runtime.providers.contracts import Registry

from ..evidence.contracts import Sink
from .contracts import (
    CallCancelled,
    CallError,
    CallSetupError,
    EvidenceError,
    Input,
    Output,
)
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    registry: Registry,
    client: httpx.AsyncClient,
    sink: Sink,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Output:
    try:
        pipe = Pipe.get(initial)
    except Exception:
        raise CallSetupError() from None
    try:
        pipe.prepare(registry=registry).estimate_input()
        provider = pipe.container.provider
        if provider is None:
            raise RuntimeError("Call preparation requires selected provider")
    except Exception:
        raise pipe.fail() from None
    try:
        for retry in range(initial.retries + 1):
            while True:
                pipe.next_attempt()
                await pipe.record("pre_credentials", sink=sink)
                await pipe.authorize_once(resolver=provider, client=client)
                if pipe.container.authorization_error is not None:
                    await pipe.record(
                        "credentials_rejected"
                        if pipe.container.authorization_error == "rejected"
                        else "credentials_failed",
                        sink=sink,
                    )
                    if pipe.may_refresh():
                        pipe.spend_refresh()
                        continue
                    raise pipe.fail()
                await pipe.record("pre_dispatch", sink=sink)
                await pipe.exchange_once(client=client, extractor=provider)
                # Never place this barrier inside exchange/provider retry classification.
                await pipe.record("post_dispatch", sink=sink)
                if pipe.container.result is not None:
                    return pipe.materialize()
                if pipe.may_refresh():
                    pipe.spend_refresh()
                    continue
                break
            if retry >= initial.retries or not pipe.generation_retryable():
                raise pipe.fail()
            pipe.container.scope = "backoff"
            await sleep(0.5 * math.ldexp(1.0, retry))
    except asyncio.CancelledError:
        await pipe.record_cancelled(sink=sink)
        raise CallCancelled(pipe.recovery()) from None
    except CallError, EvidenceError:
        raise
    except Exception:
        raise pipe.fail() from None
    raise pipe.fail()
