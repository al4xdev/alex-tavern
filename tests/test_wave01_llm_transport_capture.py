"""Production capture behavior against synthetic external HTTP byte streams."""

import asyncio
import gzip
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest

from backend_logic.llm.transport.capture.pipeline import Pipe
from backend_logic.llm.transport.capture.run import run
from backend_logic.llm.transport.contracts import ByteCount, CaptureLimitError, Header


@dataclass
class Stream(httpx.AsyncByteStream):
    parts: tuple[bytes, ...]
    error: httpx.ReadError | None = None
    waiting: asyncio.Event | None = None
    release: asyncio.Event | None = None
    iterations: int = 0
    reads: int = 0
    closes: int = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.iterations += 1
        for part in self.parts:
            self.reads += 1
            yield part
        if self.waiting is not None and self.release is not None:
            self.waiting.set()
            await self.release.wait()
        if self.error is not None:
            raise self.error

    async def aclose(self) -> None:
        self.closes += 1


async def test_capture_preserves_body_status_duplicate_headers_and_source() -> None:
    stream = Stream((b'{"text":', '"olá"}'.encode()))
    response = httpx.Response(
        401,
        headers=[
            ("Content-Length", "999"),
            ("X-Trace", "first"),
            ("X-Trace", "second"),
            ("Transfer-Encoding", "chunked"),
            ("Set-Cookie", "a=1"),
            ("Set-Cookie", "b=2"),
        ],
        stream=stream,
    )
    original_headers = tuple(response.headers.multi_items())
    result = await run(response)
    assert result.body == '{"text":"olá"}'.encode()
    assert result.status == 401  # Status admission belongs to the caller.
    assert result.headers == (
        Header("content-length", str(len(result.body))),
        Header("x-trace", "first"),
        Header("x-trace", "second"),
        Header("set-cookie", "a=1"),
        Header("set-cookie", "b=2"),
    )
    assert tuple(response.headers.multi_items()) == original_headers
    assert stream.iterations == 1
    assert stream.reads == 2
    assert stream.closes == 1  # httpx closes naturally on full consumption.


async def test_capture_counts_decoded_gzip_bytes_without_second_decompression() -> None:
    body = b"data: hello\n\n" * 100
    encoded = gzip.compress(body)
    stream = Stream((encoded[:12], encoded[12:]))
    response = httpx.Response(
        200,
        headers={"Content-Encoding": "gzip", "Content-Length": str(len(encoded))},
        stream=stream,
    )
    result = await run(response)
    assert result.body == body
    assert result.headers == (Header("content-length", str(len(body))),)
    assert response.headers["content-encoding"] == "gzip"
    assert stream.iterations == 1


async def test_decoded_size_not_compressed_size_controls_limit() -> None:
    body = b"a" * 32
    encoded = gzip.compress(body)
    assert len(encoded) < len(body)
    stream = Stream((encoded,))
    response = httpx.Response(200, headers={"content-encoding": "gzip"}, stream=stream)
    pipe = Pipe.get(response)
    with pytest.raises(CaptureLimitError) as caught:
        await pipe.read_chunks(max_bytes=ByteCount(len(encoded)))
    assert caught.value.observed == len(body)
    assert pipe.container.chunks == []
    assert pipe.container.byte_count == len(body)
    assert pipe.container.read_complete is None
    assert stream.closes == 0
    await response.aclose()
    assert stream.closes == 1


async def test_empty_body_materializes_without_content_admission() -> None:
    result = await run(httpx.Response(204, stream=Stream(())))
    assert result.body == b""
    assert result.status == 204
    assert result.headers == (Header("content-length", "0"),)


async def test_real_run_accepts_exact_limit() -> None:
    body = b"x" * (4 * 1024 * 1024)
    result = await run(httpx.Response(200, stream=Stream((body,))))
    assert result.body == body
    assert result.headers == (Header("content-length", str(len(body))),)


async def test_real_run_rejects_over_limit_and_leaves_close_to_owner() -> None:
    stream = Stream((b"x" * (4 * 1024 * 1024), b"!", b"not consumed"))
    response = httpx.Response(200, stream=stream)
    with pytest.raises(CaptureLimitError) as caught:
        await run(response)
    assert caught.value.observed == 4 * 1024 * 1024 + 1
    assert str(caught.value) == "Provider stream exceeds capture limit"
    assert stream.iterations == 1
    assert stream.reads == 2
    assert stream.closes == 0
    await response.aclose()
    assert stream.closes == 1


def test_append_keeps_prior_chunks_and_counts_rejected_chunk() -> None:
    pipe = Pipe.get(httpx.Response(200))
    assert pipe.append_chunk(b"ab", max_bytes=ByteCount(3)) is pipe
    assert pipe.append_chunk(b"", max_bytes=ByteCount(3)) is pipe
    assert pipe.append_chunk(b"c", max_bytes=ByteCount(3)) is pipe
    with pytest.raises(CaptureLimitError) as caught:
        pipe.append_chunk(b"de", max_bytes=ByteCount(3))
    assert caught.value.observed == 5
    assert pipe.container.byte_count == 5
    assert pipe.container.chunks == [b"ab", b"", b"c"]


async def test_read_error_preserves_partial_capture_without_marking_complete() -> None:
    error = httpx.ReadError("synthetic interruption")
    stream = Stream((b"partial",), error=error)
    response = httpx.Response(200, stream=stream)
    pipe = Pipe.get(response)
    with pytest.raises(httpx.ReadError) as caught:
        await pipe.read_chunks(max_bytes=ByteCount(100))
    assert caught.value is error
    assert pipe.container.chunks == [b"partial"]
    assert pipe.container.byte_count == 7
    assert pipe.container.read_complete is None
    with pytest.raises(RuntimeError, match="complete response read"):
        pipe.describe_response()
    with pytest.raises(RuntimeError, match="complete read and metadata"):
        pipe.materialize()
    assert stream.iterations == 1
    assert stream.closes == 0
    await response.aclose()


async def test_cancellation_propagates_without_retry_or_materialization() -> None:
    waiting = asyncio.Event()
    release = asyncio.Event()
    stream = Stream((b"partial",), waiting=waiting, release=release)
    response = httpx.Response(200, stream=stream)
    pipe = Pipe.get(response)
    task = asyncio.create_task(pipe.read_chunks(max_bytes=ByteCount(100)))
    await waiting.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert pipe.container.chunks == [b"partial"]
    assert pipe.container.byte_count == 7
    assert pipe.container.read_complete is None
    assert stream.iterations == 1
    assert stream.closes == 0
    await response.aclose()
    assert stream.closes == 1


async def test_stages_reject_missing_state_and_allow_valid_complete_segment() -> None:
    uninitialized = Pipe()
    with pytest.raises(RuntimeError, match="chunk storage and byte count"):
        uninitialized.append_chunk(b"", max_bytes=ByteCount(0))
    with pytest.raises(RuntimeError, match="open response and chunk storage"):
        await uninitialized.read_chunks(max_bytes=ByteCount(0))
    with pytest.raises(RuntimeError, match="complete response read"):
        uninitialized.describe_response()
    with pytest.raises(RuntimeError, match="complete read and metadata"):
        uninitialized.materialize()

    pipe = Pipe.get(httpx.Response(200, stream=Stream((b"done",))))
    await pipe.read_chunks(max_bytes=ByteCount(4))
    with pytest.raises(RuntimeError, match="complete read and metadata"):
        pipe.materialize()
    assert pipe.describe_response() is pipe
    result = pipe.materialize()
    assert result.body == b"done"
    assert result.headers == (Header("content-length", "4"),)


async def test_capture_instances_have_independent_storage() -> None:
    first = Pipe.get(httpx.Response(200, stream=Stream((b"first",))))
    second = Pipe.get(httpx.Response(201, stream=Stream((b"second",))))
    await asyncio.gather(
        first.read_chunks(max_bytes=ByteCount(6)), second.read_chunks(max_bytes=ByteCount(6))
    )
    assert first.container.chunks is not second.container.chunks
    assert first.describe_response().materialize().body == b"first"
    assert second.describe_response().materialize().body == b"second"
    assert first.container.byte_count == 5
    assert second.container.byte_count == 6
