"""Shared SSE framing and bounded capture without live provider calls."""

import asyncio
import gzip
import json

import httpx
import pytest

from src.llm.adapters.base import ProviderResponseError
from src.llm.http_body import MAX_RESPONSE_BYTES, decode_http_body, post_stream_body


@pytest.mark.asyncio
async def test_compressed_stream_decoded_only_once():
    body = b'data: {"ok":true}\n\n'
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, content=gzip.compress(body), headers={"Content-Encoding": "gzip"}
            )
        )
    ) as client:
        response = await post_stream_body(
            client, "https://example.test/responses", {"stream": True}, {}, 1
        )
    assert response.content == body and "content-encoding" not in response.headers
    assert decode_http_body(response, stream=True) == [{"event": "message", "data": {"ok": True}}]


def test_unicode_separators_inside_json_are_not_sse_delimiters():
    value = {"text": "one\u2028two\u0085three"}
    body = "data: " + json.dumps(value, ensure_ascii=False) + "\n\n"
    assert decode_http_body(httpx.Response(200, content=body.encode()), stream=True) == [
        {"event": "message", "data": value}
    ]


def test_json_body_stays_json():
    assert decode_http_body(httpx.Response(200, json={"choices": []}), stream=False) == {
        "choices": []
    }


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_sse_multiline_and_comments(newline):
    body = newline.join(
        [
            ": heartbeat",
            "event: response.completed",
            'data: {"type":',
            'data: "response.completed"}',
            "",
            "",
        ]
    )
    assert decode_http_body(httpx.Response(200, content=body), stream=True) == [
        {"event": "response.completed", "data": {"type": "response.completed"}}
    ]


@pytest.mark.parametrize("body", [b"", b"data: {}\n", b"data: nope\n\n", b"data: \xff\n\n"])
def test_sse_invalid_and_unterminated(body):
    with pytest.raises(ProviderResponseError):
        decode_http_body(httpx.Response(200, content=body), stream=True)


def test_sse_oversize():
    with pytest.raises(ProviderResponseError, match="capture"):
        decode_http_body(httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1)), stream=True)


@pytest.mark.asyncio
async def test_bounded_stream_preserves_status_and_body():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(401, content=b"rejected"))
    ) as client:
        response = await post_stream_body(
            client, "https://example.test/responses", {"stream": True}, {}, 1
        )
    assert response.status_code == 401
    assert response.content == b"rejected"


@pytest.mark.asyncio
async def test_bounded_stream_rejects_oversize():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1))
        )
    ) as client:
        with pytest.raises(ProviderResponseError, match="capture"):
            await post_stream_body(
                client, "https://example.test/responses", {"stream": True}, {}, 1
            )


class HangingStream(httpx.AsyncByteStream):
    def __init__(self):
        self.entered = asyncio.Event()
        self.closed = False

    async def __aiter__(self):
        self.entered.set()
        await asyncio.Event().wait()
        yield b"never"

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_total_stream_deadline_closes_response():
    stream = HangingStream()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))
    ) as client:
        with pytest.raises(TimeoutError):
            await post_stream_body(
                client, "https://example.test/responses", {"stream": True}, {}, 0.01
            )
    assert stream.closed


@pytest.mark.asyncio
async def test_stream_cancellation_closes_response():
    stream = HangingStream()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))
    ) as client:
        task = asyncio.create_task(
            post_stream_body(client, "https://example.test/responses", {"stream": True}, {}, 1)
        )
        await stream.entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert stream.closed
