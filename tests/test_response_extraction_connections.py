"""Real envelope/extraction wiring; synthetic provider protocol, no network or model."""

from copy import deepcopy
from dataclasses import dataclass, field
from json import JSONDecodeError
from typing import Literal

import pytest
from test_transport_envelope_connections import Fixture, install_envelope

from backend_logic.llm.response.extract.contracts import (
    ExtractedResponse,
    ExtractionError,
    ExtractionResultError,
    Input,
    ProviderContent,
    UsageDocument,
)
from backend_logic.llm.response.extract.pipeline import Pipe
from backend_logic.llm.response.extract.run import run
from backend_logic.llm.transport.contracts import CapturedResponse, DecodedBytes, Header, StatusCode
from backend_logic.llm.transport.envelope.contracts import (
    DoneSignal,
    Event,
    EventName,
    JsonEnvelope,
    JsonPayload,
    SseEnvelope,
)
from backend_logic.llm.transport.envelope.contracts import (
    Input as EnvelopeInput,
)
from backend_logic.llm.transport.envelope.contracts import (
    Output as Envelope,
)
from backend_logic.llm.transport.envelope.run import run as decode_envelope
from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.storage.files import JsonValue

type Case = Literal[
    "json",
    "empty",
    "stream",
    "done",
    "provider_mismatch",
    "json_error",
    "missing_key",
    "internal",
    "invalid_metric",
    "result_error",
]


@dataclass
class FakeExtractor:
    name: ProviderId
    case: Case
    calls: list[Envelope] = field(default_factory=list)
    returned: list[ExtractedResponse] = field(default_factory=list)

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        self.calls.append(envelope)
        if self.case == "json_error":
            raise JSONDecodeError("invalid", "private-value", 0)
        if self.case == "missing_key":
            raise KeyError("private-key")
        if self.case == "internal":
            raise RuntimeError("private-detail")
        usage: UsageDocument | None = None
        hit: TokenCount | None = None
        miss: TokenCount | None = None
        if isinstance(envelope, JsonEnvelope):
            body = envelope.value
            assert isinstance(body, dict)
            choices = body["choices"]
            assert isinstance(choices, list) and choices
            choice = choices[0]
            assert isinstance(choice, dict)
            message = choice["message"]
            assert isinstance(message, dict)
            text = message["content"]
            assert isinstance(text, str)
            raw_usage = body.get("usage")
            if isinstance(raw_usage, dict):
                usage = UsageDocument(raw_usage)
                raw_hit, raw_miss = (
                    raw_usage.get("prompt_cache_hit_tokens"),
                    raw_usage.get("prompt_cache_miss_tokens"),
                )
                assert isinstance(raw_hit, int) and not isinstance(raw_hit, bool)
                assert isinstance(raw_miss, int) and not isinstance(raw_miss, bool)
                hit, miss = TokenCount(raw_hit), TokenCount(raw_miss)
        else:
            final = envelope.events[-1]
            if final.name != "response.completed" or not isinstance(final.payload, JsonPayload):
                raise ExtractionError("invalid_envelope")
            body = final.payload.value
            assert isinstance(body, dict)
            text = body["text"]
            assert isinstance(text, str)
        if self.case == "invalid_metric":
            hit = TokenCount(-1)
        output = ExtractedResponse(ProviderContent(text), usage, hit, miss)
        self.returned.append(output)
        return output


@pytest.mark.parametrize(
    "case",
    [
        "json",
        "empty",
        "stream",
        "done",
        "provider_mismatch",
        "json_error",
        "missing_key",
        "internal",
        "invalid_metric",
        "result_error",
    ],
)
def test_wire_envelope_to_provider_content_without_regeneration(
    case: Case,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = "" if case == "empty" else "hello"
    usage: dict[str, JsonValue] = {
        "prompt_tokens": 3,
        "completion_tokens": 2,
        "prompt_cache_hit_tokens": 0,
        "prompt_cache_miss_tokens": 3,
        "detail": {"keep": True},
    }
    raw: dict[str, JsonValue] = {"choices": [{"message": {"content": text}}], "usage": usage}
    # Explicit finite wire fixtures; no general JSON/parser substitute in production.
    content_wire = b'""' if case == "empty" else b'"hello"'
    wire = (
        b'{"choices":[{"message":{"content":' + content_wire + b"}}],"
        b'"usage":{"prompt_tokens":3,"completion_tokens":2,"prompt_cache_hit_tokens":0,'
        b'"prompt_cache_miss_tokens":3,"detail":{"keep":true}}}'
    )
    planned = Fixture(wire, "json", output=JsonEnvelope(raw))
    if case == "stream":
        stream_text = 'event: response.completed\ndata: {"text":"olá"}\n\n'
        planned = Fixture(
            stream_text.encode(),
            "sse",
            stream_text,
            SseEnvelope((Event(EventName("response.completed"), JsonPayload({"text": "olá"})),)),
        )
    elif case == "done":
        stream_text = "data: [DONE]\n\n"
        planned = Fixture(
            stream_text.encode(),
            "sse",
            stream_text,
            SseEnvelope((Event(EventName("message"), DoneSignal()),)),
        )
    install_envelope(monkeypatch, planned)
    captured = CapturedResponse(
        StatusCode(200),
        (Header("content-length", str(len(planned.body))),),
        DecodedBytes(planned.body),
    )
    parsed = decode_envelope(EnvelopeInput(captured, planned.mode))
    initial = Input(ProviderId("fixture"), parsed)
    extractor = FakeExtractor(
        ProviderId("other" if case == "provider_mismatch" else "fixture"), case
    )
    original = deepcopy(parsed)
    if case == "result_error":

        def fail_terminal(self: Pipe) -> ExtractedResponse:
            assert self.container.confirmed is True
            raise RuntimeError("synthetic terminal failure")

        monkeypatch.setattr(Pipe, "materialize", fail_terminal)
    if case in {"done", "provider_mismatch", "json_error", "missing_key", "internal"}:
        with pytest.raises(ExtractionError) as failure:
            run(initial, extractor=extractor)
        expected: dict[str, str] = {
            "done": "invalid_envelope",
            "provider_mismatch": "provider_mismatch",
            "json_error": "json_payload",
            "missing_key": "missing_key",
            "internal": "internal",
        }
        assert failure.value.code == expected[case]
        assert "private" not in str(failure.value)
        assert not extractor.returned
    elif case in {"invalid_metric", "result_error"}:
        with pytest.raises(ExtractionResultError) as terminal:
            run(initial, extractor=extractor)
        assert terminal.value.initial is initial
        assert terminal.value.extracted is extractor.returned[0]
        assert terminal.value.retryable is False
    else:
        output = run(initial, extractor=extractor)
        assert output.content == ("olá" if case == "stream" else text)
        if case == "stream":
            assert output.usage is None and output.cache_hit_tokens is None
        else:
            assert output.cache_hit_tokens == 0 and output.cache_miss_tokens == 3
            assert output.usage is not None and output.usage == usage
            assert output.usage is not extractor.returned[0].usage
            detail = output.usage["detail"]
            assert isinstance(detail, dict)
            detail["keep"] = False
    assert parsed == original
    assert len(extractor.calls) == (0 if case == "provider_mismatch" else 1)
