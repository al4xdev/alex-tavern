from dataclasses import dataclass, field
from typing import Literal, NewType

import httpx

ByteCount = NewType("ByteCount", int)
StatusCode = NewType("StatusCode", int)
DecodedBytes = NewType("DecodedBytes", bytes)


@dataclass(frozen=True)
class Header:
    name: str
    value: str = field(repr=False)


@dataclass(frozen=True)
class CapturedResponse:
    """Owned Content-Encoding-decoded bytes, not character/JSON/provider admission.

    Headers describe decoded content, with no content/transfer-encoding and a corrected
    content-length. Retain duplicate headers. Not proof of successful status, bounded
    capture or an authenticated dispatch: the owner establishes those separately.
    """

    status: StatusCode
    headers: tuple[Header, ...] = field(repr=False)
    body: DecodedBytes = field(repr=False)


class CaptureLimitError(ValueError):
    def __init__(self, observed: ByteCount) -> None:
        super().__init__("Provider stream exceeds capture limit")
        self.observed = observed


class CaptureResultError(RuntimeError):
    """Private recovery after complete read; never reread or regenerate automatically."""

    def __init__(self, source: httpx.Response, chunks: tuple[bytes, ...], size: ByteCount) -> None:
        super().__init__("Provider capture result failed")
        self.source = source
        self.chunks = chunks
        self.size = size
        self.retryable: Literal[False] = False
