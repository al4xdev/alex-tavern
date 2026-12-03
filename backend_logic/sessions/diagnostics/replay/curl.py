"""Owner-runtime curl transport for replay experiments (source replay.curl_transport).

An httpx transport, so the UNCHANGED logical call still owns authorization, evidence,
envelope/extraction and failure classification; only the physical send differs.
Fixed flags, isolated environment, bounded in-memory captures. stderr is drained but
never surfaced: a subprocess diagnostic must not export an access/refresh token.
"""

import asyncio

import httpx

# Header names curl derives itself; Accept-Encoding is dropped so the body stays identity.
_DERIVED_HEADERS = frozenset({"host", "content-length", "accept-encoding", "connection"})


def _config_quote(value: str) -> str:
    if any(ord(char) < 32 and char not in "\n\r\t" for char in value):
        raise httpx.TransportError("Invalid curl configuration value")
    return (
        '"'
        + value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        + '"'
    )


async def _bounded_read(stream: asyncio.StreamReader, *, limit: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while chunk := await stream.read(65536):
        size += len(chunk)
        if size > limit:
            raise httpx.TransportError("Curl response exceeds capture limit")
        chunks.append(chunk)
    return b"".join(chunks)


class CurlTransport(httpx.AsyncBaseTransport):
    def __init__(self, *, executable: str, max_time_seconds: float, capture_bytes: int) -> None:
        self._executable = executable
        self._max_time = max_time_seconds
        self._capture = capture_bytes

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        payload = (await request.aread()).decode("utf-8")
        lines = [
            "url = " + _config_quote(str(request.url)),
            "request = " + _config_quote(request.method),
            "silent",
            "show-error",
            'noproxy = "*"',
            'proto = "=http,https"',
            "max-redirs = 0",
            f"max-time = {self._max_time}",
            f"max-filesize = {self._capture}",
            'write-out = "\\n%{http_code}"',
            "data-binary = " + _config_quote(payload),
        ]
        for key, value in request.headers.items():
            if key.lower() in _DERIVED_HEADERS:
                continue
            if any(char in key + value for char in "\r\n\x00") or ":" in key:
                raise httpx.TransportError("Invalid provider credential header")
            lines.append("header = " + _config_quote(key + ": " + value))
        config_bytes = ("\n".join(lines) + "\n").encode()
        if len(config_bytes) > self._capture:
            raise httpx.TransportError("Curl request exceeds capture limit")
        process: asyncio.subprocess.Process | None = None
        tasks: list[asyncio.Task[bytes]] = []
        try:
            async with asyncio.timeout(self._max_time + 2):
                process = await asyncio.create_subprocess_exec(
                    self._executable,
                    "--disable",
                    "--config",
                    "-",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env={"PATH": "/usr/bin:/bin"},
                )
                stdin, stdout, stderr = process.stdin, process.stdout, process.stderr
                if stdin is None or stdout is None or stderr is None:
                    raise httpx.TransportError("Curl pipes are unavailable")
                # Drain while writing: a large error body must not deadlock the input pipe.
                tasks = [
                    asyncio.create_task(_bounded_read(stdout, limit=self._capture)),
                    asyncio.create_task(_bounded_read(stderr, limit=self._capture)),
                ]
                stdin.write(config_bytes)
                await stdin.drain()
                stdin.close()
                output, _diagnostic = await asyncio.gather(*tasks)
                code = await process.wait()
        except TimeoutError:
            raise httpx.TimeoutException("Curl provider transport timed out") from None
        finally:
            if process is not None and process.returncode is None:
                process.kill()
                await process.wait()
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        if code != 0:
            raise httpx.TransportError("Curl provider transport failed")
        body, separator, status = output.rpartition(b"\n")
        if not separator or len(status) != 3 or not status.isdigit():
            raise httpx.TransportError("Curl returned no valid HTTP status")
        return httpx.Response(int(status), content=body, request=request)
