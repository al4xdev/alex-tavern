from dataclasses import dataclass, field
from typing import Literal, NewType

from backend_logic.storage.files import JsonValue

from ..contracts import CapturedResponse

EventName = NewType("EventName", str)


@dataclass(frozen=True)
class JsonPayload:
    value: JsonValue = field(repr=False)


@dataclass(frozen=True)
class DoneSignal:
    """Literal [DONE] framing marker, NOT proof of provider completion or final text."""

    kind: Literal["done"] = field(default="done", init=False)


@dataclass(frozen=True)
class Event:
    name: EventName
    payload: JsonPayload | DoneSignal = field(repr=False)


@dataclass(frozen=True)
class JsonEnvelope:
    """External wire JSON; not model content, finite DecodedJson or role-domain data."""

    value: JsonValue = field(repr=False)
    kind: Literal["json"] = field(default="json", init=False)


@dataclass(frozen=True)
class SseEnvelope:
    events: tuple[Event, ...] = field(repr=False)
    kind: Literal["sse"] = field(default="sse", init=False)


type Output = JsonEnvelope | SseEnvelope


@dataclass(frozen=True)
class Input:
    """Owner checked HTTP status; envelope comes from bound request, not content sniffing."""

    response: CapturedResponse = field(repr=False)
    envelope: Literal["json", "sse"]


type ErrorCode = Literal[
    "json", "utf8", "stream_size", "invalid_frame", "unterminated", "no_events"
]


class EnvelopeError(ValueError):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code = code


class EnvelopeResultError(RuntimeError):
    """Private parsed candidates survive internal failure; never regenerate for it."""

    def __init__(
        self, initial: Input, json: JsonEnvelope | None, events: tuple[Event, ...] | None
    ) -> None:
        super().__init__("Provider envelope result failed")
        self.initial = initial
        self.json = json
        self.events = events
        self.retryable: Literal[False] = False
