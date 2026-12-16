"""Source-derived wire fixtures exercise the real envelope run, without parser mocks."""

import math
from typing import Literal

import pytest

from backend_logic.llm.transport.contracts import (
    ByteCount,
    CapturedResponse,
    DecodedBytes,
    Header,
    StatusCode,
)
from backend_logic.llm.transport.envelope.contracts import (
    DoneSignal,
    EnvelopeError,
    ErrorCode,
    Event,
    EventName,
    Input,
    JsonEnvelope,
    JsonPayload,
    SseEnvelope,
)
from backend_logic.llm.transport.envelope.pipeline import Pipe
from backend_logic.llm.transport.envelope.run import run


def initial(body: bytes, mode: Literal["json", "sse"] = "sse") -> Input:
    return Input(
        CapturedResponse(
            StatusCode(200),
            (Header("content-type", "application/octet-stream"),),
            DecodedBytes(body),
        ),
        mode,
    )


def test_sse_framing_names_newlines_and_payload_distinctions() -> None:
    source = initial(
        b'\xef\xbb\xbf: comment\r\nevent: progress\r\ndata: {"text":\r\n'
        b'data: "private value", "items": [true, 2]}\r\nid: ignored\r\n\r\n'
        b"event:\rdata: null\r\rdata: [DONE]\n\n"
        b'event:  spaced\ndata: "tail"\n\n'
    )
    result = run(source)
    assert result == SseEnvelope(
        (
            Event(
                EventName("progress"),
                JsonPayload({"text": "private value", "items": [True, 2]}),
            ),
            Event(EventName(""), JsonPayload(None)),
            Event(EventName("message"), DoneSignal()),
            Event(EventName(" spaced"), JsonPayload("tail")),
        )
    )
    assert source.response.body.find(b"private value") >= 0


def test_done_is_a_marker_not_required_for_framing_success() -> None:
    assert run(initial(b"data: [DONE]\n\n")) == SseEnvelope(
        (Event(EventName("message"), DoneSignal()),)
    )
    assert run(initial(b"data: 0\n\n")) == SseEnvelope(
        (Event(EventName("message"), JsonPayload(0)),)
    )


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b"", "no_events"),
        (b": comment\nunknown: ignored\n\n", "no_events"),
        (b"event: discarded\n\n", "no_events"),
        (b"data: 1\n", "unterminated"),
        (b"data: 1", "unterminated"),
        (b"data: 1\n\nevent:", "unterminated"),
        (b"data: 1\n\ndata: 2\n", "unterminated"),
        (b"data\n\n", "invalid_frame"),
        (b"data: [DONE] \n\n", "invalid_frame"),
        (b"data: private-invalid-text\n\n", "invalid_frame"),
        (b"data: \xff\n\n", "utf8"),
    ],
)
def test_sse_rejects_incomplete_invalid_and_empty_streams(body: bytes, code: ErrorCode) -> None:
    with pytest.raises(EnvelopeError) as caught:
        run(initial(body))
    assert caught.value.code == code
    assert str(caught.value) == code
    assert caught.value.__cause__ is None


def test_ignored_tail_and_event_reset_follow_source() -> None:
    assert run(initial(b"event: unused\n\ndata: true\n\n: tail\nevent: message\n")) == (
        SseEnvelope((Event(EventName("message"), JsonPayload(True)),))
    )


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-16-le", "utf-32", "utf-32-be"])
def test_json_byte_encoding_detection_and_duplicate_keys(encoding: str) -> None:
    body = '{"name": "old", "name": "caf\u00e9", "nested": [null, false]}'.encode(encoding)
    assert run(initial(body, "json")) == JsonEnvelope(
        {"name": "caf\u00e9", "nested": [None, False]}
    )


@pytest.mark.parametrize("mode", ["json", "sse"])
def test_nonfinite_extensions_remain_external_wire_values(mode: Literal["json", "sse"]) -> None:
    raw = b'{"duplicate": 1, "duplicate": 2, "nan": NaN, "inf": Infinity, "neg": -Infinity}'
    result = run(initial(raw if mode == "json" else b"data: " + raw + b"\n\n", mode))
    if isinstance(result, SseEnvelope):
        payload = result.events[0].payload
        assert isinstance(payload, JsonPayload)
        value = payload.value
    else:
        value = result.value
    assert isinstance(value, dict)
    assert value["duplicate"] == 2
    nan = value["nan"]
    assert isinstance(nan, float) and math.isnan(nan)
    assert value["inf"] == math.inf
    assert value["neg"] == -math.inf


@pytest.mark.parametrize("body", [b"", b"{broken-private", b"\xff", b"```json\n{}\n```", b"{} {}"])
def test_json_failures_have_fixed_error_code(body: bytes) -> None:
    with pytest.raises(EnvelopeError) as caught:
        run(initial(body, "json"))
    assert caught.value.code == "json"
    assert str(caught.value) == "json"
    assert caught.value.__cause__ is None


def test_null_and_empty_collections_are_completed_json_results() -> None:
    assert run(initial(b"null", "json")) == JsonEnvelope(None)
    assert run(initial(b"[]", "json")) == JsonEnvelope([])
    assert run(initial(b"{}", "json")) == JsonEnvelope({})


def test_stream_limit_is_inclusive_and_json_is_not_capped() -> None:
    body = b"data: 1\n\n"
    pipe = Pipe.get(initial(body))
    assert pipe.check_stream_size(max_bytes=ByteCount(len(body))) is pipe
    assert pipe.decode_text(encoding="utf-8-sig").frame_events().materialize() == SseEnvelope(
        (Event(EventName("message"), JsonPayload(1)),)
    )
    rejected = Pipe.get(initial(body))
    with pytest.raises(EnvelopeError, match="stream_size"):
        rejected.check_stream_size(max_bytes=ByteCount(len(body) - 1))
    assert rejected.container.stream_size_checked is None
    huge = b" " * (4 * 1024 * 1024 + 1)
    with pytest.raises(EnvelopeError, match="stream_size"):
        run(initial(huge + b"\xff"))
    assert run(initial(huge + b"null", "json")) == JsonEnvelope(None)


def test_deep_wire_values_have_no_extra_admission_depth_cap() -> None:
    for mode in ("json", "sse"):
        body = b"[" * 600 + b"null" + b"]" * 600
        if mode == "sse":
            body = b"data: " + body + b"\n\n"
        result = run(initial(body, mode))
        if isinstance(result, JsonEnvelope):
            value = result.value
        else:
            payload = result.events[0].payload
            assert isinstance(payload, JsonPayload)
            value = payload.value
        for _ in range(600):
            assert isinstance(value, list) and len(value) == 1
            value = value[0]
        assert value is None


def test_stages_require_input_and_completion_without_assert_guards() -> None:
    with pytest.raises(RuntimeError, match="input"):
        Pipe().materialize()
    json_pipe = Pipe.get(initial(b"null", "json"))
    with pytest.raises(RuntimeError, match="not been decoded"):
        json_pipe.materialize()
    with pytest.raises(RuntimeError, match="SSE input"):
        json_pipe.check_stream_size(max_bytes=ByteCount(10))
    sse_pipe = Pipe.get(initial(b"data: null\n\n"))
    with pytest.raises(RuntimeError, match="size must be checked"):
        sse_pipe.decode_text(encoding="utf-8-sig")
    with pytest.raises(RuntimeError, match="Decoded SSE"):
        sse_pipe.frame_events()
    with pytest.raises(RuntimeError, match="not been framed"):
        sse_pipe.materialize()
    with pytest.raises(RuntimeError, match="JSON input"):
        sse_pipe.decode_json()


def test_failed_tail_does_not_publish_partial_events_and_materialize_reuses_json() -> None:
    pipe = Pipe.get(initial(b"data: 1\n\ndata: 2\n"))
    pipe.check_stream_size(max_bytes=ByteCount(100)).decode_text(encoding="utf-8-sig")
    with pytest.raises(EnvelopeError, match="unterminated"):
        pipe.frame_events()
    assert pipe.container.events is None
    assert pipe.container.text == "data: 1\n\ndata: 2\n"
    other = Pipe.get(initial(b"null", "json")).decode_json()
    assert other.materialize() is other.materialize()
    assert other.container is not pipe.container
