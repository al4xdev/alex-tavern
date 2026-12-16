"""One real exchange composition; finite missing leaves, never real provider traffic."""

import asyncio
import json
from collections.abc import AsyncIterator
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Literal

import httpx
import pytest

from backend_logic.llm.credentials.contracts import Credentials
from backend_logic.llm.exchange import run as exchanging
from backend_logic.llm.exchange.contracts import (
    ExchangeCancelled,
    ExchangeError,
    Input,
    Observation,
    StatusFailure,
)
from backend_logic.llm.exchange.pipeline import Pipe as ExchangePipe
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    Fresh,
    JsonObject,
    JsonSchema,
    Message,
    PreparedRequest,
    RequestBody,
    ResponseContract,
    SchemaName,
    Text,
)
from backend_logic.llm.request.prepare.run import run as prepare_request
from backend_logic.llm.response.extract.contracts import ExtractedResponse, ProviderContent
from backend_logic.llm.response.parse.contracts import TextOutput
from backend_logic.llm.response.parse.pipeline import Pipe as ParsingPipe
from backend_logic.llm.structured.admit.contracts import DecodedJson
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.target.contracts import ApiBase, EffectiveTarget, ModelName
from backend_logic.llm.transport.contracts import StatusCode
from backend_logic.llm.transport.envelope.contracts import JsonEnvelope
from backend_logic.llm.transport.envelope.contracts import Output as Envelope
from backend_logic.runtime.config.providers.contracts import ProviderId, TimeoutSeconds, TokenCount
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue


class Adapter:
    name = ProviderId("fixture")

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        assert initial.target.model == "model" and initial.output_tokens == 16
        assert initial.messages[-1] == Message("user", "visible material")
        messages: list[JsonValue] = []
        for item in initial.messages:
            assert isinstance(item, Message), "This finite adapter only models textual fixtures"
            messages.append({"role": item.role, "content": item.content})
        body: dict[str, JsonValue] = {
            "model": "model",
            "messages": messages,
            "format": initial.response.kind,
        }
        if initial.schema_envelope is not None:
            body["schema"] = initial.schema_envelope["schema"]
        return PreparedRequest(
            initial.target,
            AbsoluteEndpoint("https://fixture.invalid/generate"),
            RequestBody(body),
            initial.messages,
            initial.output_tokens,
            "json",
        )

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        assert prepared.target == target and prepared.body["model"] == "model"
        assert prepared.body["format"] in ("text", "json_object", "json_schema")


def initial(kind: Literal["text", "json", "schema"] = "json") -> Input:
    response: ResponseContract
    if kind == "text":
        response = Text()
    elif kind == "schema":
        response = JsonSchema(
            SchemaName("speech"),
            decode_schema(
                {
                    "type": "object",
                    "properties": {"speech": {"type": "string"}},
                    "required": ["speech"],
                    "additionalProperties": False,
                }
            ),
        )
    else:
        response = JsonObject()
    prepared = prepare_request(
        Fresh(
            EffectiveTarget(
                ProviderId("fixture"), ModelName("model"), ApiBase("https://fixture.invalid"), False
            ),
            (Message("user", "visible material"),),
            response,
            TokenCount(16),
            "Portuguese",
        ),
        adapter=Adapter(),
    )
    return Input(
        Observation(SessionId("session-private"), 4, "director", 1, "", "operation-private"),
        prepared.request,
        prepared.response,
        Credentials({"Authorization": "Bearer fixture-token"}, ("fixture-token",), True),
        TimeoutSeconds(3.0),
    )


@dataclass
class Extractor:
    raw: str
    name: ProviderId = ProviderId("fixture")
    calls: list[Envelope] = field(default_factory=list)

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        assert envelope == JsonEnvelope({"choices": [{"message": {"content": self.raw}}]})
        self.calls.append(deepcopy(envelope))
        return ExtractedResponse(ProviderContent(self.raw), None, None, None)


class Bytes(httpx.AsyncByteStream):
    def __init__(self, raw: bytes) -> None:
        self.raw = raw
        self.reads = 0
        self.closes = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.reads += 1
        yield self.raw

    async def aclose(self) -> None:
        self.closes += 1


def finite_transport(monkeypatch: pytest.MonkeyPatch, expected: Input) -> None:
    async def opening(pipe: ExchangePipe, *, client: httpx.AsyncClient) -> ExchangePipe:
        assert pipe.container.input == expected and pipe.container.started is not None
        request = client.build_request(
            "POST",
            "https://fixture.invalid/generate",
            json=expected.request.body,
            headers={"Authorization": "Bearer fixture-token"},
            timeout=3.0,
        )
        pipe.container.phase = "dispatch"
        pipe.container.dispatched = True
        pipe.container.response = await client.send(request, stream=True, follow_redirects=False)
        pipe.container.status = StatusCode(pipe.container.response.status_code)
        return pipe

    async def closing(pipe: ExchangePipe) -> ExchangePipe:
        if pipe.container.response is not None:
            await pipe.container.response.aclose()
            pipe.container.closed = True
        return pipe

    monkeypatch.setattr(ExchangePipe, "open_response", opening)
    monkeypatch.setattr(ExchangePipe, "close_response", closing)


def finite_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    def decode(pipe: ParsingPipe) -> ParsingPipe:
        assert pipe.container.input is not None
        assert pipe.container.input.content == '{"speech":"raw — prose"}'
        pipe.container.decoded = DecodedJson({"speech": "raw — prose"})
        return pipe

    monkeypatch.setattr(ParsingPipe, "decode_content", decode)


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("kind", ["text", "json", "schema"])
async def test_prepared_request_crosses_real_capture_envelope_extraction_and_admission(
    monkeypatch: pytest.MonkeyPatch,
    finite: bool,
    kind: Literal["text", "json", "schema"],
) -> None:
    source = initial(kind)
    before = deepcopy(source)
    raw = "raw — prose" if kind == "text" else '{"speech":"raw — prose"}'
    extractor = Extractor(raw)
    envelope: JsonValue = {"choices": [{"message": {"content": raw}}]}
    stream = Bytes(json.dumps(envelope).encode())
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert (
            request.content
            == json.dumps(source.request.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        assert request.headers["Authorization"] == "Bearer fixture-token"
        assert (
            b"session-private" not in request.content
            and b"operation-private" not in request.content
        )
        return httpx.Response(200, stream=stream)

    if finite:
        finite_transport(monkeypatch, source)
        finite_parser(monkeypatch)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await exchanging.run(source, client=client, extractor=extractor)
        assert not client.is_closed
    assert len(requests) == stream.reads == stream.closes == len(extractor.calls) == 1
    assert result.receipt.dispatched and result.receipt.closed and not result.receipt.close_failed
    assert result.receipt.status == 200 and result.receipt.observation == source.observation
    if isinstance(result.admitted, TextOutput):
        assert result.admitted.content == "raw — prose"
    else:
        assert result.admitted.value == {"speech": "raw — prose"}
    assert result.receipt.captured == result.captured and result.receipt.admitted == result.admitted
    assert source == before


@pytest.mark.parametrize("status", [401, 403, 429])
async def test_status_failure_retains_response_without_extraction_or_retry(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    source = initial()
    finite_transport(monkeypatch, source)
    stream = Bytes(b'{"error":"provider-private"}')
    requests: list[httpx.Request] = []
    extractor = Extractor("unused")

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ExchangeError) as failed:
            await exchanging.run(source, client=client, extractor=extractor)
    receipt = failed.value.recovery
    assert receipt.failure == StatusFailure(StatusCode(status))
    assert receipt.captured is not None and receipt.captured.body == b'{"error":"provider-private"}'
    assert receipt.extracted is None and receipt.admitted is None and receipt.closed
    assert len(requests) == stream.reads == stream.closes == 1 and extractor.calls == []
    assert "provider-private" not in str(failed.value)


async def test_close_failure_keeps_admitted_result_and_never_regenerates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = initial()
    finite_transport(monkeypatch, source)
    finite_parser(monkeypatch)
    raw = '{"speech":"raw — prose"}'
    extractor = Extractor(raw)
    envelope: JsonValue = {"choices": [{"message": {"content": raw}}]}
    stream = Bytes(json.dumps(envelope).encode())
    requests: list[httpx.Request] = []

    async def close_failure(pipe: ExchangePipe) -> ExchangePipe:
        assert pipe.container.admitted is not None
        raise RuntimeError("fixture-token close failure")

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, stream=stream)

    monkeypatch.setattr(ExchangePipe, "close_response", close_failure)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ExchangeError) as failed:
            await exchanging.run(source, client=client, extractor=extractor)
    receipt = failed.value.recovery
    assert receipt.close_failed and receipt.admitted is not None
    assert receipt.extracted is not None and receipt.extracted.content == raw
    assert len(requests) == 1 and "fixture-token" not in str(failed.value)


async def test_cancellation_retains_send_boundary_and_is_not_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = initial()
    finite_transport(monkeypatch, source)
    entered = asyncio.Event()
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        entered.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        task = asyncio.create_task(
            exchanging.run(source, client=client, extractor=Extractor("unused"))
        )
        await entered.wait()
        task.cancel()
        with pytest.raises(ExchangeCancelled) as failed:
            await task
        assert not client.is_closed
    assert failed.value.recovery.dispatched and failed.value.recovery.captured is None
    assert len(requests) == 1


async def test_provider_mismatch_precedes_send(monkeypatch: pytest.MonkeyPatch) -> None:
    source = initial()
    finite_transport(monkeypatch, source)

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("no dispatch")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(ExchangeError) as failed:
            await exchanging.run(
                source, client=client, extractor=Extractor("unused", ProviderId("other"))
            )
    assert not failed.value.recovery.dispatched and failed.value.recovery.captured is None
    assert not failed.value.recovery.close_failed
