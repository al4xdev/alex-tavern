from dataclasses import dataclass, field
from typing import Literal

from .contracts import Event, Input, JsonEnvelope


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    stream_size_checked: Literal[True] | None = None
    text: str | None = field(default=None, repr=False)
    events: tuple[Event, ...] | None = field(default=None, repr=False)
    json: JsonEnvelope | None = field(default=None, repr=False)
