import asyncio
import time
from collections.abc import Callable

import httpx

from ..response.extract.contracts import ExtractionError, ExtractionResultError, Extractor
from ..response.parse.contracts import ContentError
from ..structured.admit.contracts import AdmissionResultError, RootShapeError
from ..structured.value.contracts import ValueResultError, ValueValidationError
from ..transport.contracts import CaptureLimitError, CaptureResultError
from ..transport.envelope.contracts import EnvelopeError, EnvelopeResultError
from .contracts import (
    ExchangeCancelled,
    ExchangeError,
    ExchangeSetupError,
    Input,
    InternalFailure,
    NativeTimeoutFailure,
    Output,
    TransportFailure,
)
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    client: httpx.AsyncClient,
    extractor: Extractor,
    clock: Callable[[], float] = time.monotonic,
) -> Output:
    try:
        pipe = Pipe.get(initial).begin(clock=clock)
    except Exception:
        raise ExchangeSetupError() from None
    try:
        pipe.require_extractor(extractor=extractor)
        # Source http_body23–27 bounds streaming opening/capture as a whole;
        # non-stream requests only have HTTPX phase timeouts. Neither is a call-wide
        # retry/backoff deadline. Capture remains bounded at 4MiB in both modes here.
        if initial.request.envelope == "sse":
            async with asyncio.timeout(initial.timeout):
                await pipe.open_response(client=client)
                await pipe.capture_response()
        else:
            await pipe.open_response(client=client)
            await pipe.capture_response()
        pipe.check_status()
        if pipe.container.failure is None:
            pipe.decode_envelope().extract_content(extractor=extractor).admit_content()
    except asyncio.CancelledError:
        pipe.container.cancelled = True
    except httpx.TimeoutException:
        pipe.container.failure = TransportFailure("timeout")
    except TimeoutError:
        pipe.container.failure = NativeTimeoutFailure(pipe.container.phase)
    except httpx.RequestError:
        pipe.container.failure = TransportFailure("request")
    except (
        CaptureLimitError,
        CaptureResultError,
        EnvelopeError,
        EnvelopeResultError,
        ExtractionError,
        ExtractionResultError,
        ContentError,
        RootShapeError,
        AdmissionResultError,
        ValueValidationError,
        ValueResultError,
    ) as error:
        pipe.container.failure = error
    except Exception:
        pipe.container.failure = InternalFailure(pipe.container.phase)

    # This is outside provider/parse exception classification. Cleanup failure after
    # successful inference must not become a reason for another generation attempt.
    try:
        await pipe.close_response()
    except asyncio.CancelledError:
        pipe.container.cancelled = True
        pipe.container.close_failed = True
    except Exception:
        pipe.container.close_failed = True
    try:
        pipe.finish(clock=clock)
    except Exception:
        pipe.container.failure = InternalFailure("materialize")
    if pipe.container.cancelled:
        raise ExchangeCancelled(pipe.recovery()) from None
    if pipe.container.failure is not None or pipe.container.close_failed:
        raise ExchangeError(pipe.recovery()) from None
    try:
        return pipe.materialize()
    except Exception:
        pipe.container.failure = InternalFailure("materialize")
        raise ExchangeError(pipe.recovery()) from None
