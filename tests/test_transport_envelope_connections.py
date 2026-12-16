"""Real capture/framing runs with isolated HTTP streams and finite parser leaves."""

import asyncio
import gzip
import math
from collections.abc import AsyncIterator
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Literal, Self

import httpx
import pytest

from backend_logic.llm.transport.capture.container import Container as CaptureContainer
from backend_logic.llm.transport.capture.pipeline import Pipe as Capture
from backend_logic.llm.transport.capture.run import run as capture
from backend_logic.llm.transport.contracts import (
    ByteCount,
    CapturedResponse,
    CaptureLimitError,
    CaptureResultError,
    DecodedBytes,
    Header,
    StatusCode,
)
from backend_logic.llm.transport.envelope.container import Container as EnvelopeContainer
from backend_logic.llm.transport.envelope.contracts import (
    DoneSignal,
    EnvelopeError,
    EnvelopeResultError,
    ErrorCode,
    Event,
    EventName,
    Input,
    JsonEnvelope,
    JsonPayload,
    Output,
    SseEnvelope,
)
from backend_logic.llm.transport.envelope.pipeline import Pipe as Envelope
from backend_logic.llm.transport.envelope.run import run as envelope

type CaptureCase = Literal[
    "plain",
    "gzip",
    "exact",
    "oversize",
    "read_error",
    "metadata_error",
    "result_error",
    "unauthorized",
]
type EnvelopeCase = Literal[
    "sse",
    "multiline",
    "null_done",
    "done_only",
    "empty_name",
    "ignored",
    "tail",
    "pending_name",
    "invalid_frame",
    "comments",
    "utf8",
    "large_sse",
    "json",
    "null",
    "utf16",
    "utf32",
    "duplicate",
    "nonfinite",
    "invalid_json",
    "large_json",
    "terminal",
]


@dataclass
class Chunks(httpx.AsyncByteStream):
    parts: tuple[bytes, ...]
    fail: bool = False
    waiting: asyncio.Event | None = None
    release: asyncio.Event | None = None
    reads: int = 0
    closes: int = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for part in self.parts:
            self.reads += 1
            yield part
            if self.fail:
                raise httpx.ReadError("synthetic interrupted stream")
            if self.waiting is not None and self.release is not None:
                self.waiting.set()
                await self.release.wait()

    async def aclose(self) -> None:
        self.closes += 1


@dataclass
class CaptureSimulation(CaptureContainer):
    failure: Literal["none", "metadata", "result"] = "none"


class SimulatedCapture(Capture):
    def __init__(self) -> None:
        self.container: CaptureSimulation = CaptureSimulation()

    def append_chunk(self, chunk: bytes, *, max_bytes: ByteCount) -> Self:
        assert max_bytes == 4 * 1024 * 1024
        assert self.container.byte_count is not None and self.container.chunks is not None
        self.container.byte_count = ByteCount(self.container.byte_count + len(chunk))
        if self.container.byte_count > max_bytes:
            raise CaptureLimitError(self.container.byte_count)
        self.container.chunks.append(chunk)
        return self

    def describe_response(self) -> Self:
        assert self.container.read_complete is True
        source = self.container.input
        assert source is not None and self.container.byte_count is not None
        if self.container.failure == "metadata":
            raise RuntimeError("synthetic metadata failure")
        self.container.status = StatusCode(source.status_code)
        self.container.headers = tuple(
            Header(name, value)
            for name, value in source.headers.multi_items()
            if name not in {"content-encoding", "transfer-encoding", "content-length"}
        ) + (Header("content-length", str(self.container.byte_count)),)
        return self

    def materialize(self) -> CapturedResponse:
        assert self.container.status is not None and self.container.headers is not None
        assert self.container.chunks is not None and self.container.read_complete is True
        if self.container.failure == "result":
            raise RuntimeError("synthetic capture terminal failure")
        return CapturedResponse(
            self.container.status,
            self.container.headers,
            DecodedBytes(b"".join(self.container.chunks)),
        )


def install_capture(monkeypatch: pytest.MonkeyPatch) -> SimulatedCapture:
    parent = SimulatedCapture()

    def factory(initial: httpx.Response) -> Capture:
        parent.container.input = initial
        parent.container.chunks = []
        parent.container.byte_count = ByteCount(0)
        return parent

    monkeypatch.setattr(Capture, "get", staticmethod(factory))
    return parent


@dataclass(frozen=True)
class Fixture:
    body: bytes
    mode: Literal["json", "sse"]
    normalized: str | None = None
    output: Output | None = None
    error: ErrorCode | None = None


def fixture(case: EnvelopeCase) -> Fixture:
    event = Event(EventName("message"), JsonPayload({"text": "olá"}))
    if case in {"sse", "terminal"}:
        text = 'data: {"text":"olá"}\n\n'
        return Fixture(text.encode(), "sse", text, SseEnvelope((event,)))
    if case == "multiline":
        raw = '\ufeff: heartbeat\r\nevent: final\r\ndata: {"text":\r\ndata: "olá"}\r\n\r\n'
        normalized = ': heartbeat\nevent: final\ndata: {"text":\ndata: "olá"}\n\n'
        return Fixture(
            raw.encode(),
            "sse",
            normalized,
            SseEnvelope((Event(EventName("final"), event.payload),)),
        )
    if case == "null_done":
        text = "data: null\n\ndata: [DONE]\n\n"
        return Fixture(
            text.encode(),
            "sse",
            text,
            SseEnvelope(
                (
                    Event(EventName("message"), JsonPayload(None)),
                    Event(EventName("message"), DoneSignal()),
                )
            ),
        )
    if case == "done_only":
        text = "data: [DONE]\n\n"
        return Fixture(
            text.encode(), "sse", text, SseEnvelope((Event(EventName("message"), DoneSignal()),))
        )
    if case == "empty_name":
        text = "event:\ndata: null\n\n"
        return Fixture(
            text.encode(), "sse", text, SseEnvelope((Event(EventName(""), JsonPayload(None)),))
        )
    if case == "ignored":
        text = "id: 2\nretry: 500\n: heartbeat\ndata: 1\n\n"
        return Fixture(
            text.encode(), "sse", text, SseEnvelope((Event(EventName("message"), JsonPayload(1)),))
        )
    failures: dict[str, tuple[str, ErrorCode]] = {
        "tail": ('data: {"text":"olá"}\n', "unterminated"),
        "pending_name": ("event: final\n", "unterminated"),
        "invalid_frame": ("data: private-invalid\n\n", "invalid_frame"),
        "comments": (": heartbeat\n\n", "no_events"),
    }
    if case in failures:
        text, code = failures[case]
        return Fixture(text.encode(), "sse", text, error=code)
    if case == "utf8":
        return Fixture(b"\xff", "sse", error="utf8")
    if case == "large_sse":
        return Fixture(b"x" * (4 * 1024 * 1024 + 1), "sse", error="stream_size")
    if case == "json":
        return Fixture(
            b'{"choices":[{"message":{"content":"hello"}}]}',
            "json",
            output=JsonEnvelope({"choices": [{"message": {"content": "hello"}}]}),
        )
    if case == "null":
        return Fixture(b"null", "json", output=JsonEnvelope(None))
    if case in {"utf16", "utf32"}:
        return Fixture(
            '{"ok":true}'.encode("utf-16" if case == "utf16" else "utf-32"),
            "json",
            output=JsonEnvelope({"ok": True}),
        )
    if case == "duplicate":
        return Fixture(b'{"n":1,"n":2}', "json", output=JsonEnvelope({"n": 2}))
    if case == "nonfinite":
        return Fixture(b'{"n":NaN}', "json", output=JsonEnvelope({"n": float("nan")}))
    if case == "invalid_json":
        return Fixture(b"", "json", error="json")
    assert case == "large_json"
    value = "x" * (4 * 1024 * 1024 + 1)
    return Fixture(('"' + value + '"').encode(), "json", output=JsonEnvelope(value))


@dataclass
class EnvelopeSimulation(EnvelopeContainer):
    fixture: Fixture | None = None
    events_seen: list[str] = field(default_factory=list)
    fail_terminal: bool = False


class SimulatedEnvelope(Envelope):
    def __init__(self) -> None:
        self.container: EnvelopeSimulation = EnvelopeSimulation()

    def check_stream_size(self, *, max_bytes: ByteCount) -> Self:
        self.container.events_seen.append("size")
        assert max_bytes == 4 * 1024 * 1024 and self.container.input is not None
        if len(self.container.input.response.body) > max_bytes:
            raise EnvelopeError("stream_size")
        self.container.stream_size_checked = True
        return self

    def decode_text(self, *, encoding: str) -> Self:
        self.container.events_seen.append("text")
        assert encoding == "utf-8-sig" and self.container.stream_size_checked is True
        assert self.container.input is not None
        try:
            self.container.text = (
                self.container.input.response.body.decode(encoding)
                .replace("\r\n", "\n")
                .replace("\r", "\n")
            )
        except UnicodeDecodeError:
            raise EnvelopeError("utf8") from None
        return self

    def frame_events(self) -> Self:
        self.container.events_seen.append("frames")
        planned = self.container.fixture
        assert planned is not None and self.container.text == planned.normalized
        if planned.error is not None:
            raise EnvelopeError(planned.error)
        assert isinstance(planned.output, SseEnvelope)
        self.container.events = deepcopy(planned.output.events)
        return self

    def decode_json(self) -> Self:
        self.container.events_seen.append("json")
        planned = self.container.fixture
        assert planned is not None
        if planned.error is not None:
            raise EnvelopeError(planned.error)
        assert isinstance(planned.output, JsonEnvelope)
        self.container.json = deepcopy(planned.output)
        return self

    def materialize(self) -> Output:
        self.container.events_seen.append("result")
        if self.container.fail_terminal:
            raise RuntimeError("synthetic envelope terminal failure")
        if self.container.json is not None:
            return self.container.json
        assert self.container.events is not None
        return SseEnvelope(self.container.events)


def install_envelope(monkeypatch: pytest.MonkeyPatch, planned: Fixture) -> SimulatedEnvelope:
    parent = SimulatedEnvelope()
    parent.container.fixture = planned

    def factory(initial: Input) -> Envelope:
        assert initial.response.body == planned.body and initial.envelope == planned.mode
        parent.container.input = initial
        return parent

    monkeypatch.setattr(Envelope, "get", staticmethod(factory))
    return parent


@pytest.mark.parametrize(
    "case",
    [
        "sse",
        "multiline",
        "null_done",
        "done_only",
        "empty_name",
        "ignored",
        "tail",
        "pending_name",
        "invalid_frame",
        "comments",
        "utf8",
        "large_sse",
        "json",
        "null",
        "utf16",
        "utf32",
        "duplicate",
        "nonfinite",
        "invalid_json",
        "large_json",
        "terminal",
    ],
)
def test_envelope_selected_mode_and_finite_wire_fixtures(
    case: EnvelopeCase, monkeypatch: pytest.MonkeyPatch
) -> None:
    planned = fixture(case)
    parent = install_envelope(monkeypatch, planned)
    parent.container.fail_terminal = case == "terminal"
    # Deliberately SSE Content-Type even for JSON: explicit mode, not content sniffing.
    snapshot = CapturedResponse(
        StatusCode(200), (Header("content-type", "text/event-stream"),), DecodedBytes(planned.body)
    )
    initial = Input(snapshot, planned.mode)
    if planned.error is not None:
        with pytest.raises(EnvelopeError) as failure:
            envelope(initial)
        assert failure.value.code == planned.error and "private-invalid" not in str(failure.value)
        assert "result" not in parent.container.events_seen
        if case == "large_sse":
            assert parent.container.events_seen == ["size"]
        elif case == "utf8":
            assert parent.container.events_seen == ["size", "text"]
    elif case == "terminal":
        with pytest.raises(EnvelopeResultError) as terminal:
            envelope(initial)
        assert terminal.value.initial is initial and terminal.value.retryable is False
        assert terminal.value.events == parent.container.events
        assert parent.container.events_seen == ["size", "text", "frames", "result"]
    else:
        output = envelope(initial)
        if case == "nonfinite":
            assert isinstance(output, JsonEnvelope) and isinstance(output.value, dict)
            number = output.value["n"]
            assert isinstance(number, float) and math.isnan(number)
        else:
            assert output == planned.output
        assert parent.container.events_seen == (
            ["json", "result"] if planned.mode == "json" else ["size", "text", "frames", "result"]
        )
        if case == "null_done":
            assert isinstance(output, SseEnvelope)
            assert output.events[0].payload == JsonPayload(None)
            assert isinstance(output.events[1].payload, DoneSignal)
        if case == "null":
            assert parent.container.json is not None and parent.container.json.value is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "plain",
        "gzip",
        "exact",
        "oversize",
        "read_error",
        "metadata_error",
        "result_error",
        "unauthorized",
    ],
)
async def test_open_stream_capture_to_envelope_and_resource_close(
    case: CaptureCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    planned = fixture("sse")
    body = planned.body
    if case in {"exact", "oversize"}:
        body = b"x" * (4 * 1024 * 1024 + (case == "oversize"))
    elif case == "unauthorized":
        body = b'{"error":"rejected"}'
    wire = gzip.compress(body) if case == "gzip" else body
    chunks = Chunks((wire[:8], wire[8:]), fail=case == "read_error")
    capture_pipe = install_capture(monkeypatch)
    envelope_pipe = install_envelope(monkeypatch, planned)
    if case in {"metadata_error", "result_error"}:
        capture_pipe.container.failure = "metadata" if case == "metadata_error" else "result"
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "POST" and request.url.host == "fixture.invalid"
        headers = [("x-repeat", "one"), ("x-repeat", "two"), ("transfer-encoding", "chunked")]
        if case == "gzip":
            headers.append(("content-encoding", "gzip"))
        return httpx.Response(
            401 if case == "unauthorized" else 200, headers=headers, stream=chunks
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        async with client.stream("POST", "https://fixture.invalid/stream") as response:
            if case == "oversize":
                with pytest.raises(CaptureLimitError) as oversized:
                    await capture(response)
                assert oversized.value.observed == 4 * 1024 * 1024 + 1
                assert capture_pipe.container.chunks == [wire[:8]]
                assert capture_pipe.container.read_complete is None
            elif case == "read_error":
                with pytest.raises(httpx.ReadError):
                    await capture(response)
                assert chunks.reads == 1 and capture_pipe.container.read_complete is None
            elif case in {"metadata_error", "result_error"}:
                with pytest.raises(CaptureResultError) as terminal:
                    await capture(response)
                assert terminal.value.source is response and terminal.value.retryable is False
                assert b"".join(terminal.value.chunks) == body
                assert terminal.value.size == len(body)
                assert capture_pipe.container.read_complete is True
            else:
                captured = await capture(response)
                assert captured.body == body and capture_pipe.container.byte_count == len(body)
                assert captured.status == (401 if case == "unauthorized" else 200)
                assert Header("content-length", str(len(body))) in captured.headers
                assert [
                    header.value for header in captured.headers if header.name == "x-repeat"
                ] == ["one", "two"]
                assert not any(
                    header.name in {"content-encoding", "transfer-encoding"}
                    for header in captured.headers
                )
                if case in {"plain", "gzip"}:
                    assert envelope(Input(captured, "sse")) == planned.output
                else:
                    assert not envelope_pipe.container.events_seen
        assert chunks.closes == 1 and response.is_closed
    assert len(requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["cancel", "deadline"])
async def test_caller_deadline_and_cancellation_close_partial_stream(
    mode: Literal["cancel", "deadline"],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = install_capture(monkeypatch)
    waiting, release = asyncio.Event(), asyncio.Event()
    chunks = Chunks((b"data:", b"never-read"), waiting=waiting, release=release)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "fixture.invalid"
        return httpx.Response(200, stream=chunks)

    async def consume() -> CapturedResponse:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
            client.stream("POST", "https://fixture.invalid/stream") as response,
        ):
            return await capture(response)

    if mode == "deadline":
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0):
                await consume()
    else:
        task = asyncio.create_task(consume())
        try:
            async with asyncio.timeout(2):
                await waiting.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            if not task.done():
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
    assert chunks.closes == 1 and chunks.reads == 1
    assert parent.container.read_complete is None and parent.container.chunks == [b"data:"]
