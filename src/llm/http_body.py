"""Bounded HTTP bodies and provider-neutral JSON-valued SSE framing."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from src.llm.adapters.base import ProviderResponseError

MAX_RESPONSE_BYTES = 4 * 1024 * 1024


async def post_stream_body(
    client: httpx.AsyncClient,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> httpx.Response:
    """Capture a stream within one total deadline, not a per-chunk timeout."""
    async with asyncio.timeout(timeout):
        async with client.stream(
            "POST", url, json=payload, headers=headers, timeout=httpx.Timeout(timeout)
        ) as response:
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise ProviderResponseError("Provider stream exceeds capture limit")
                chunks.append(chunk)
            # aiter_bytes already decoded Content-Encoding. Reusing that header
            # would decompress a second time when materializing the response.
            decoded_headers = httpx.Headers(response.headers)
            decoded_headers.pop("content-encoding", None)
            decoded_headers.pop("transfer-encoding", None)
            decoded_headers["content-length"] = str(size)
            return httpx.Response(
                response.status_code,
                headers=decoded_headers,
                content=b"".join(chunks),
                request=response.request,
            )


def decode_http_body(response: httpx.Response, *, stream: bool) -> object:
    """Keep event framing separate from adapter-owned terminal-event semantics."""
    if not stream:
        return response.json()
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise ProviderResponseError("Provider stream exceeds capture limit")
    try:
        text = response.content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ProviderResponseError("Provider stream is not UTF-8") from None
    # SSE permits CR, LF and CRLF. A final event without its empty line is
    # incomplete and must not be accepted as a confirmed provider result.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    events: list[dict[str, Any]] = []
    data: list[str] = []
    event = "message"
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()  # A trailing delimiter is not itself an empty SSE line.
    for line in lines:
        if not line:
            if data:
                raw = "\n".join(data)
                if raw == "[DONE]":
                    events.append({"event": event, "data": None})
                else:
                    try:
                        value = json.loads(raw)
                    except json.JSONDecodeError:
                        raise ProviderResponseError(
                            "Provider stream contains invalid JSON"
                        ) from None
                    events.append({"event": event, "data": value})
            data = []
            event = "message"
            continue
        if line.startswith(":"):
            continue
        field, separator, value = line.partition(":")
        if separator and value.startswith(" "):
            value = value[1:]
        if field == "data":
            data.append(value)
        elif field == "event":
            event = value
    if data or event != "message":
        raise ProviderResponseError("Provider stream has an unterminated event")
    if not events:
        raise ProviderResponseError("Provider stream contains no events")
    return events
