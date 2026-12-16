from dataclasses import dataclass, field
from typing import Literal

import httpx

from ..contracts import ByteCount, Header, StatusCode


@dataclass
class Container:
    input: httpx.Response | None = field(default=None, repr=False)
    chunks: list[bytes] | None = field(default=None, repr=False)
    byte_count: ByteCount | None = None
    read_complete: Literal[True] | None = None
    status: StatusCode | None = None
    headers: tuple[Header, ...] | None = field(default=None, repr=False)
