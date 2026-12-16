import json
from typing import Self, TypeGuard

from backend_logic.storage.files import JsonValue

from ..contracts import ByteCount
from .container import Container
from .contracts import (
    DoneSignal,
    EnvelopeError,
    Event,
    EventName,
    Input,
    JsonEnvelope,
    JsonPayload,
    Output,
    SseEnvelope,
)


def _is_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_object(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def _is_wire_value(value: object) -> TypeGuard[JsonValue]:
    """Narrow decoded JSON, retaining nonfinite numbers and the decoder's depth limit."""
    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if item is None or isinstance(item, (bool, int, float, str)):
            continue
        if _is_array(item):
            pending.extend(item)
        elif _is_object(item):
            for key, child in item.items():
                if not isinstance(key, str):
                    return False
                pending.append(child)
        else:
            return False
    return True


def _decode_wire(raw: str | bytes) -> JsonValue:
    value: object = json.loads(raw)
    if not _is_wire_value(value):
        raise TypeError("JSON decoder returned an unsupported value")
    return value


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def check_stream_size(self, *, max_bytes: ByteCount) -> Self:
        """SSE only: reject decoded body larger than max_bytes, even bypassing capture.

        Source has no corresponding JSON-envelope cap here; do not silently add one.
        """
        initial = self.container.input
        if initial is None or initial.envelope != "sse":
            raise RuntimeError("SSE input is required")
        if len(initial.response.body) > max_bytes:
            raise EnvelopeError("stream_size")
        self.container.stream_size_checked = True
        return self

    def decode_text(self, *, encoding: str) -> Self:
        """After size gate, strict passed encoding (UTF-8 with optional BOM), no fallback.

        Normalize CRLF and CR to LF for SSE framing, preserving data text otherwise.
        """
        initial = self.container.input
        if initial is None or initial.envelope != "sse":
            raise RuntimeError("SSE input is required")
        if self.container.stream_size_checked is not True:
            raise RuntimeError("Stream size must be checked before decoding")
        try:
            text = initial.response.body.decode(encoding)
        except UnicodeDecodeError:
            raise EnvelopeError("utf8") from None
        self.container.text = text.replace("\r\n", "\n").replace("\r", "\n")
        return self

    def frame_events(self) -> Self:
        """Dispatch only on actual empty line, not a single final newline; reject tail.

        Default event name is message; preserve explicit event name (including empty),
        join data lines with LF, remove only one leading space after colon, ignore
        comments and unknown fields, reset name/data after empty lines. Reject invalid
        JSON frames, pending data/nondefault event at EOF and zero dispatched events.
        Literal [DONE] becomes DoneSignal, JSON null becomes JsonPayload(None): preserve
        information source erased to None, without inventing terminal success. Concrete
        adapters must decide terminal/refusal semantics; framing alone never does.
        JSON payloads retain source Python decoder semantics (last duplicate key wins;
        nonfinite extensions are not silently declared finite). No arbitrary depth cap.
        """
        initial = self.container.input
        text = self.container.text
        if initial is None or initial.envelope != "sse" or text is None:
            raise RuntimeError("Decoded SSE text is required")
        events: list[Event] = []
        data: list[str] = []
        name = "message"
        lines = text.split("\n")
        if lines[-1] == "":
            lines.pop()
        for line in lines:
            if not line:
                if data:
                    raw = "\n".join(data)
                    payload: JsonPayload | DoneSignal
                    if raw == "[DONE]":
                        payload = DoneSignal()
                    else:
                        try:
                            payload = JsonPayload(_decode_wire(raw))
                        except json.JSONDecodeError:
                            raise EnvelopeError("invalid_frame") from None
                    events.append(Event(EventName(name), payload))
                data = []
                name = "message"
                continue
            if line.startswith(":"):
                continue
            field, separator, value = line.partition(":")
            if separator and value.startswith(" "):
                value = value[1:]
            if field == "data":
                data.append(value)
            elif field == "event":
                name = value
        if data or name != "message":
            raise EnvelopeError("unterminated")
        if not events:
            raise EnvelopeError("no_events")
        self.container.events = tuple(events)
        return self

    def decode_json(self) -> Self:
        """Decode bytes using source JSON byte semantics, including UTF-8/16/32 detection.

        Preserve source duplicate-key/nonfinite behavior at this external wire boundary.
        This is not the model-content parser or finite/domain admission. Root null is a
        completed JsonEnvelope(None), not absence; invalid JSON raises EnvelopeError.
        No Content-Type guessing, markdown repair, extraction or retry.
        """
        initial = self.container.input
        if initial is None or initial.envelope != "json":
            raise RuntimeError("JSON input is required")
        try:
            value = _decode_wire(initial.response.body)
        except json.JSONDecodeError, UnicodeDecodeError:
            raise EnvelopeError("json") from None
        self.container.json = JsonEnvelope(value)
        return self

    def materialize(self) -> Output:
        """Require selected branch completed, return its envelope, never final model text."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Envelope input is required")
        if initial.envelope == "json":
            if self.container.json is None:
                raise RuntimeError("JSON envelope has not been decoded")
            return self.container.json
        if self.container.events is None:
            raise RuntimeError("SSE events have not been framed")
        return SseEnvelope(self.container.events)
