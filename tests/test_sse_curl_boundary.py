"""Real local curl/SSE framing boundary; no upstream calls or credentials."""

import asyncio
import json

import pytest

from src.llm.http_body import decode_http_body
from src.llm.replay import curl_transport


@pytest.mark.asyncio
async def test_actual_curl_captures_sse_from_local_http_server():
    seen = []
    tasks = set()
    event = {"type": "response.completed", "response": {"status": "completed"}}
    body = ("event: response.completed\ndata: " + json.dumps(event) + "\n\n").encode()

    async def handle(reader, writer):
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            length = next(
                int(line.split(b":", 1)[1])
                for line in header.split(b"\r\n")
                if line.lower().startswith(b"content-length:")
            )
            seen.append(json.loads(await reader.readexactly(length)))
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                b"Connection: close\r\nContent-Length: "
                + str(len(body)).encode()
                + b"\r\n\r\n"
                + body
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    def accept(reader, writer):
        task = asyncio.create_task(handle(reader, writer))
        tasks.add(task)

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    try:
        port = server.sockets[0].getsockname()[1]
        response = await curl_transport(
            f"http://127.0.0.1:{port}/responses", {"stream": True}, {}, 5
        )
        assert response.status_code == 200
        assert decode_http_body(response, stream=True) == [
            {"event": "response.completed", "data": event}
        ]
        assert seen == [{"stream": True}]
    finally:
        server.close()
        await server.wait_closed()
        await asyncio.gather(*tasks)
