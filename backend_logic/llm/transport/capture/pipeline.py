from typing import Self

import httpx

from ..contracts import (
    ByteCount,
    CapturedResponse,
    CaptureLimitError,
    DecodedBytes,
    Header,
    StatusCode,
)
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: httpx.Response) -> Self:
        pipe = cls()
        pipe.container.input = initial
        pipe.container.chunks = []
        pipe.container.byte_count = ByteCount(0)
        return pipe

    async def read_chunks(self, *, max_bytes: ByteCount) -> Self:
        """Consume once, counting decompressed bytes; caller owns open/close/deadline.

        No dispatch, status admission, credentials or retry. Stream/read/cancellation
        errors propagate; parent must close on all paths and retain attempt evidence.
        """
        if self.container.input is None or self.container.chunks is None:
            raise RuntimeError("capture requires an open response and chunk storage")
        async for chunk in self.container.input.aiter_bytes():
            self.append_chunk(chunk, max_bytes=max_bytes)
        self.container.read_complete = True
        return self

    def append_chunk(self, chunk: bytes, *, max_bytes: ByteCount) -> Self:
        """Increase observed byte_count before limit test; append only within limit.

        Exactly max_bytes is allowed. Raise CaptureLimitError above it; no truncation,
        second iterator or buffering an offending chunk. Empty complete body is legal
        here, although its later JSON/SSE admission can fail.
        """
        if self.container.chunks is None or self.container.byte_count is None:
            raise RuntimeError("capture requires chunk storage and byte count")
        self.container.byte_count = ByteCount(self.container.byte_count + len(chunk))
        if self.container.byte_count > max_bytes:
            raise CaptureLimitError(self.container.byte_count)
        self.container.chunks.append(chunk)
        return self

    def describe_response(self) -> Self:
        """After complete read, retain status and duplicate headers, normalize encodings.

        Remove content-encoding/transfer-encoding; replace content-length with decoded
        byte_count. Do not create an httpx.Response that decompresses the body again.
        Status errors are handled by the caller before envelope/provider admission.
        """
        if (
            self.container.input is None
            or self.container.read_complete is not True
            or self.container.byte_count is None
        ):
            raise RuntimeError("capture metadata requires a complete response read")
        headers = httpx.Headers(self.container.input.headers)
        headers.pop("content-encoding", None)
        headers.pop("transfer-encoding", None)
        headers["content-length"] = str(self.container.byte_count)
        self.container.status = StatusCode(self.container.input.status_code)
        self.container.headers = tuple(Header(name, value) for name, value in headers.multi_items())
        return self

    def materialize(self) -> CapturedResponse:
        """Require complete read/metadata; join owned chunks into decoded bytes once."""
        if (
            self.container.read_complete is not True
            or self.container.chunks is None
            or self.container.status is None
            or self.container.headers is None
        ):
            raise RuntimeError("capture result requires a complete read and metadata")
        return CapturedResponse(
            self.container.status,
            self.container.headers,
            DecodedBytes(b"".join(self.container.chunks)),
        )
