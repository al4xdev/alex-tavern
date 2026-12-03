"""Recorded SSE traverses the same exchange without adapting or reinstructing it."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace

import httpx
import pytest
from test_llm_exchange_connections import Adapter, Bytes, initial

from backend_logic.llm.exchange.contracts import ExchangeError, NativeTimeoutFailure
from backend_logic.llm.exchange.run import run
from backend_logic.llm.request.contracts import (
    AdapterInput,
    PreparedRequest,
    Recorded,
    RequestBody,
    Text,
)
from backend_logic.llm.request.prepare.run import run as prepare
from backend_logic.llm.response.extract.contracts import ExtractedResponse, ProviderContent
from backend_logic.llm.response.parse.contracts import TextOutput
from backend_logic.llm.transport.envelope.contracts import (
    DoneSignal,
    Event,
    EventName,
    JsonPayload,
    SseEnvelope,
)
from backend_logic.llm.transport.envelope.contracts import (
    Output as Envelope,
)
from backend_logic.runtime.config.providers.contracts import ProviderId, TimeoutSeconds


class RecordedAdapter(Adapter):
    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        raise AssertionError("Recorded request must not be adapted twice")


class StreamingExtractor:
    name = ProviderId("fixture")

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        # Exact simulated provider terminal contract, not a universal DONE heuristic.
        assert envelope == SseEnvelope(
            (
                Event(
                    EventName("completion"), JsonPayload({"text": "raw — prose", "complete": True})
                ),
                Event(EventName("message"), DoneSignal()),
            )
        )
        return ExtractedResponse(ProviderContent("raw — prose"), None, None, None)


async def test_recorded_sse_runs_real_capture_and_preserves_raw_selected_content() -> None:
    source = initial("text")
    body = RequestBody({**source.request.body, "stream": True})
    candidate = replace(source.request, body=body, envelope="sse")
    prepared = prepare(Recorded(candidate.target, candidate, Text()), adapter=RecordedAdapter())
    source = replace(source, request=prepared.request, response=prepared.response)
    stream = Bytes(
        (
            'event: completion\r\ndata: {"text":"raw — prose","complete":true}\r\n\r\n'
            "data: [DONE]\r\n\r\n"
        ).encode()
    )
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert b'"stream":true' in request.content
        assert source.request.effective_messages == candidate.effective_messages
        return httpx.Response(200, stream=stream, headers={"content-type": "text/event-stream"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await run(source, client=client, extractor=StreamingExtractor())
        assert not client.is_closed
    assert result.admitted == TextOutput(ProviderContent("raw — prose"))
    assert len(requests) == stream.reads == stream.closes == 1
    assert result.receipt.closed and not result.receipt.close_failed
    assert result.captured.body == stream.raw


async def test_sse_total_capture_deadline_is_not_httpx_timeout_or_user_cancellation() -> None:
    source = initial("text")
    candidate = replace(
        source.request, envelope="sse", body=RequestBody({**source.request.body, "stream": True})
    )
    prepared = prepare(Recorded(candidate.target, candidate, Text()), adapter=RecordedAdapter())
    source = replace(source, request=prepared.request, timeout=TimeoutSeconds(0.01))
    entered = asyncio.Event()
    requests: list[httpx.Request] = []

    class Blocked(httpx.AsyncByteStream):
        closes: int = 0

        async def __aiter__(self) -> AsyncIterator[bytes]:
            entered.set()
            await asyncio.Event().wait()
            yield b"unreachable"

        async def aclose(self) -> None:
            self.closes += 1

    stream = Blocked()

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ExchangeError) as failed:
            await run(source, client=client, extractor=StreamingExtractor())
        assert not client.is_closed
    receipt = failed.value.recovery
    assert entered.is_set() and receipt.failure == NativeTimeoutFailure("capture")
    assert receipt.dispatched and receipt.status == 200 and receipt.captured is None
    assert receipt.closed and not receipt.close_failed and stream.closes == len(requests) == 1
