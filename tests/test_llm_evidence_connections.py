"""Pure evidence preparation across real typed records; never a persistent journal."""

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from typing import Literal
from urllib.parse import quote, quote_plus

import httpx
import pytest

from backend_logic.llm.estimate.contracts import CharacterCount, EstimatedTokens, PromptEstimate
from backend_logic.llm.evidence.contracts import Input, SchemaEvidence
from backend_logic.llm.evidence.prepare import run as preparing
from backend_logic.llm.evidence.prepare.pipeline import Pipe
from backend_logic.llm.exchange.contracts import (
    Failure,
    InternalFailure,
    NativeTimeoutFailure,
    Observation,
    Recovery,
    StatusFailure,
    TransportFailure,
)
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    BoundRequest,
    ClientRelativeEndpoint,
    ContentField,
    JsonObject,
    JsonSchema,
    Message,
    PreparedRequest,
    RequestBody,
    RoleField,
    SchemaName,
    Text,
    WireMessage,
)
from backend_logic.llm.response.extract.contracts import (
    ExtractedResponse,
    ExtractionError,
    ExtractionResultError,
    ProviderContent,
    UsageDocument,
)
from backend_logic.llm.response.extract.contracts import Input as ExtractionInput
from backend_logic.llm.response.parse import run as parsing
from backend_logic.llm.response.parse.contracts import ContentError
from backend_logic.llm.response.parse.contracts import Input as ParsingInput
from backend_logic.llm.structured.admit.contracts import (
    AdmissionResultError,
    DecodedJson,
    RootShapeError,
)
from backend_logic.llm.structured.admit.contracts import Input as AdmissionInput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.structured.value.contracts import Input as ValueInput
from backend_logic.llm.structured.value.contracts import ValueResultError, ValueValidationError
from backend_logic.llm.target.contracts import ApiBase, EffectiveTarget, ModelName
from backend_logic.llm.transport.contracts import (
    ByteCount,
    CapturedResponse,
    CaptureLimitError,
    CaptureResultError,
    DecodedBytes,
    StatusCode,
)
from backend_logic.llm.transport.envelope.contracts import (
    EnvelopeError,
    EnvelopeResultError,
    JsonEnvelope,
)
from backend_logic.llm.transport.envelope.contracts import Input as EnvelopeInput
from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue


def initial(
    *,
    body: dict[str, JsonValue] | None = None,
    secrets: tuple[str, ...] = ("grant-1",),
    envelope: Literal["json", "sse"] = "json",
) -> Input:
    # Mid-pipeline fixture: bound, verified wire JSON, not an arbitrary domain record.
    characters = len("effective grant-1 — unchanged") + len("visible")
    return Input(
        Observation(SessionId("session"), 3, "director", 2, "hint_omitted", "operation"),
        "post_dispatch",
        "exchange",
        (Message("user", "submitted grant-1"),),
        BoundRequest(
            PreparedRequest(
                EffectiveTarget(
                    ProviderId("fixture"),
                    ModelName("model"),
                    ApiBase("https://fixture.invalid"),
                    True,
                ),
                AbsoluteEndpoint("https://fixture.invalid/generate"),
                RequestBody({"nested": [{"text": "grant-1"}]} if body is None else body),
                (Message("system", "effective grant-1 — unchanged"), Message("user", "visible")),
                TokenCount(23),
                envelope,
            )
        ),
        PromptEstimate(CharacterCount(characters), EstimatedTokens(characters // 4)),
        None,
        secrets,
        Text(),
    )


def recovered(
    source: Input,
    *,
    body: bytes | None = b"{}",
    content: str | None = None,
    admitted: bool = False,
    failure: Failure | None = None,
) -> Input:
    captured = None if body is None else CapturedResponse(StatusCode(200), (), DecodedBytes(body))
    extracted = (
        None if content is None else ExtractedResponse(ProviderContent(content), None, None, None)
    )
    return replace(
        source,
        recovery=Recovery(
            source.observation,
            "admit",
            True,
            StatusCode(200),
            None if body is None else ByteCount(len(body)),
            0.125,
            True,
            False,
            captured,
            extracted,
            parsing.run(ParsingInput(ProviderContent(content or ""), source.response))
            if admitted
            else None,
            failure,
        ),
    )


def test_semantic_schema_survives_wire_json_object_mode_and_uses_real_encoding() -> None:
    definition: JsonValue = {
        "type": "object",
        "properties": {"speech": {"type": "string", "description": "grant-1"}},
        "required": ["speech"],
        "additionalProperties": False,
    }
    source = replace(
        initial(body={"response_format": {"type": "json_object"}}),
        response=JsonSchema(SchemaName("schema-grant-1"), decode_schema(definition)),
    )
    source = recovered(source, content='{"speech":"grant-1"}', admitted=True)
    before = deepcopy(source)
    pipe = Pipe.get(source).project()
    assert pipe.container.record is not None
    projected = pipe.container.record.request.response
    assert isinstance(projected, SchemaEvidence) and projected.definition == definition
    result = pipe.sanitize().materialize()
    semantic = result.request.response
    assert isinstance(semantic, SchemaEvidence) and semantic.name == "schema-[REDACTED]"
    assert semantic.kind == "json_schema"
    assert semantic.definition == {
        "type": "object",
        "properties": {"speech": {"type": "string", "description": "[REDACTED]"}},
        "required": ["speech"],
        "additionalProperties": False,
    }
    assert result.request.body == {"response_format": {"type": "json_object"}}
    # 29 effective system characters plus seven user characters, before redaction.
    assert result.input_estimate == PromptEstimate(CharacterCount(36), EstimatedTokens(9))
    assert result.response is not None and result.response.admitted
    assert result.response.content == '{"speech": "[REDACTED]"}'
    semantic.definition["properties"] = {}
    assert projected.definition == definition and source == before


def test_schema_secret_key_masks_and_closed_response_kinds() -> None:
    source = replace(
        initial(secrets=()),
        response=JsonSchema(
            SchemaName("fixture"),
            decode_schema({"type": "object", "properties": {"password": {"type": "string"}}}),
        ),
    )
    result = preparing.run(source)
    assert isinstance(result.request.response, SchemaEvidence)
    assert result.request.response.definition == {
        "type": "object",
        "properties": {"password": "[REDACTED]"},
    }
    assert preparing.run(initial()).request.response == Text()
    assert preparing.run(replace(initial(), response=JsonObject())).request.response == JsonObject()


def test_usage_and_cache_metrics_come_only_from_confirmed_extraction_and_are_detached() -> None:
    source = recovered(
        initial(secrets=("grant-1", "123")), body=b" " * 120 + b"{} ", content="grant-1"
    )
    assert source.recovery is not None and source.recovery.extracted is not None
    usage = UsageDocument({"total_tokens": 99, "echo": "grant-1", "nested": {"api_key": "unknown"}})
    source = replace(
        source,
        recovery=replace(
            source.recovery,
            extracted=replace(
                source.recovery.extracted,
                usage=usage,
                cache_hit_tokens=TokenCount(0),
                cache_miss_tokens=TokenCount(9),
            ),
        ),
    )
    before = deepcopy(source)
    result = preparing.run(source)
    assert result.response is not None
    assert result.response.received_bytes == 123
    assert result.response.usage == {
        "total_tokens": 99,
        "echo": "[REDACTED]",
        "nested": {"api_key": "[REDACTED]"},
    }
    assert result.response.cache_hit_tokens == 0 and result.response.cache_miss_tokens == 9
    assert result.response.failure_code is None and source == before
    result.response.usage["echo"] = "observer mutation"
    assert usage["echo"] == "grant-1"


def test_known_failure_codes_are_metadata_not_exception_text() -> None:
    source = recovered(initial(secrets=("json",)), failure=ContentError("json"))
    result = preparing.run(source)
    assert result.response is not None and result.response.failure_code == "json"
    assert result.response.failure_kind == "content"
    assert result.response.usage is None and result.response.cache_hit_tokens is None
    assert result.response.cache_miss_tokens is None


def test_all_free_text_redacted_but_closed_enums_and_numeric_metadata_preserved() -> None:
    source = initial(secrets=("grant-1", "private", "hint_omitted", "user", "3"))
    source = replace(
        source,
        observation=Observation(
            SessionId("private-session"), 3, "private director", 2, "hint_omitted", "private-op"
        ),
        input_estimate=PromptEstimate(
            CharacterCount(len("user private — prose")),
            EstimatedTokens(len("user private — prose") // 4),
        ),
        request=BoundRequest(
            replace(
                source.request,
                target=EffectiveTarget(
                    ProviderId("private-provider"),
                    ModelName("private-model"),
                    ApiBase("https://private.invalid"),
                    True,
                ),
                destination=ClientRelativeEndpoint("/private/generate"),
                effective_messages=(Message("user", "user private — prose"),),
                body=RequestBody({"grant-1-key": "private", "count": 3, "truth": True}),
            )
        ),
    )
    source = recovered(
        source, body=b'{"debug":"grant-1"}', content="private — grant-1", admitted=True
    )
    before = deepcopy(source)
    result = preparing.run(source)
    assert result.observation.session_id == "[REDACTED]-session"
    assert result.observation.agent == "[REDACTED] director"
    assert result.observation.operation_id == "[REDACTED]-op"
    assert result.observation.guard_retry == "[REDACTED]"
    assert result.observation.turn_number == 3 and result.observation.attempt == 2
    assert result.phase == "post_dispatch" and result.scope == "exchange"
    assert result.request.provider == "[REDACTED]-provider"
    assert result.request.model == "[REDACTED]-model"
    assert result.request.api_base == "https://[REDACTED].invalid"
    assert result.request.destination == "/[REDACTED]/generate"
    assert (
        result.request.destination_kind == "client_relative" and result.request.envelope == "json"
    )
    # Provider role values are wire data, not protected internal enum metadata.
    assert result.request.effective_messages == (
        WireMessage((RoleField("[REDACTED]"), ContentField("[REDACTED] [REDACTED] — prose"))),
    )
    assert result.request.body == {"[REDACTED]-key": "[REDACTED]", "count": 3, "truth": True}
    assert result.request.thinking_enabled is True and result.request.output_tokens == 23
    # Measurement is the original effective content, not its longer redacted presentation.
    assert result.input_estimate == PromptEstimate(CharacterCount(20), EstimatedTokens(5))
    assert result.submitted_messages == (
        WireMessage((RoleField("[REDACTED]"), ContentField("submitted [REDACTED]"))),
    )
    assert result.response is not None
    assert result.response.content == "[REDACTED] — [REDACTED]" and result.response.admitted
    assert result.response.body == '{"debug": "[REDACTED]"}'
    assert result.response.status == 200 and result.response.elapsed_seconds == 0.125
    assert source == before
    assert "private" not in repr(result) and "grant-1" not in repr(result.request)
    # Sanitized display identity never changes the caller's routing SessionId.
    assert source.observation.session_id == "private-session"


@pytest.mark.parametrize(
    "key",
    [
        "apiKey",
        "ACCESS_TOKEN",
        "refresh-token",
        "idToken",
        "AUTHORIZATION",
        "client_secret",
        "deviceCode",
        "PASSWORD",
        "token",
        "secret",
        "cookie",
        "Set-Cookie",
    ],
)
def test_secret_named_keys_mask_unknown_values_at_any_wire_nesting(key: str) -> None:
    source = initial(body={"outer": [{key: {"unregistered": "sensitive"}, "safe": 5}]}, secrets=())
    result = preparing.run(source)
    assert result.request.body == {"outer": [{key: "[REDACTED]", "safe": 5}]}
    assert source.request.body == {"outer": [{key: {"unregistered": "sensitive"}, "safe": 5}]}


def test_nested_embedded_json_and_escaped_keys_are_sanitized_recursively() -> None:
    inner = '{"api\\u005fkey":"unregistered","public":"grant-1"}'
    outer_value: JsonValue = {"nested": [inner], "safe": "kept"}
    outer = json.dumps(outer_value)
    source = recovered(initial(body={"embedded": outer}), body=outer.encode(), content=inner)
    result = preparing.run(source)
    expected_inner = '{"api_key": "[REDACTED]", "public": "[REDACTED]"}'
    expected_value: JsonValue = {"nested": [expected_inner], "safe": "kept"}
    expected_outer = json.dumps(expected_value)
    assert result.request.body == {"embedded": expected_outer}
    assert result.response is not None
    assert result.response.body == expected_outer and result.response.content == expected_inner
    assert source.recovery is not None and source.recovery.extracted is not None
    assert source.recovery.extracted.content == inner


def test_known_secret_variants_and_longest_first_without_empty_secret_replacement() -> None:
    secret = 'x/a b"\\\n雪'
    spellings = (
        secret,
        quote(secret),
        quote(secret, safe=""),
        quote_plus(secret),
        json.dumps(secret, ensure_ascii=False)[1:-1],
        json.dumps(secret, ensure_ascii=True)[1:-1],
    )
    source = initial(
        body={"text": " | ".join(spellings) + " | grant-10 | grant-1"},
        secrets=("", "grant-1", "grant-10", secret),
    )
    result = preparing.run(source)
    assert result.request.body == {"text": " | ".join(["[REDACTED]"] * 8)}


def test_malformed_embedded_json_still_redacts_known_literals_without_repair() -> None:
    raw = '{"token":"grant-1", malformed'
    source = recovered(initial(body={"text": raw}), body=raw.encode(), content=raw)
    result = preparing.run(source)
    expected = '{"token":"[REDACTED]", malformed'
    assert result.request.body == {"text": expected}
    assert result.response is not None
    assert result.response.body == expected and result.response.content == expected


def test_unchanged_embedded_json_retains_exact_whitespace_escapes_bom_and_numbers() -> None:
    raw = '\ufeff \n { "text" : "\\u96ea", "number": -0.0, "bool":true } \t'
    source = recovered(
        initial(body={"text": raw, "number": 1.0}, secrets=()), body=raw.encode(), content=raw
    )
    result = preparing.run(source)
    assert result.request.body == {"text": raw, "number": 1.0}
    assert type(result.request.body["number"]) is float
    assert (
        result.response is not None
        and result.response.body == raw
        and result.response.content == raw
    )


def test_bom_is_preserved_when_valid_json_requires_key_masking() -> None:
    raw = '\ufeff{"api_key":"not-in-known-values"}'
    source = recovered(initial(secrets=()), body=raw.encode())
    result = preparing.run(source)
    assert result.response is not None and result.response.body == '\ufeff{"api_key": "[REDACTED]"}'


def test_projection_and_sanitization_are_independent_detached_snapshots() -> None:
    source = initial(body={"nested": [{"text": "grant-1"}], "empty": []})
    pipe = Pipe.get(source).project()
    assert pipe.container.record is not None
    projected = pipe.container.record
    source.request.body["nested"] = "later caller mutation"
    assert projected.request.body["nested"] == [{"text": "grant-1"}]
    result = pipe.sanitize().materialize()
    assert result.request.body["nested"] == [{"text": "[REDACTED]"}]
    result.request.body["nested"] = "later observer mutation"
    assert projected.request.body["nested"] == [{"text": "grant-1"}]
    assert source.request.body["nested"] == "later caller mutation"
    assert result.request.body is not projected.request.body


def test_recorded_attempt_never_fabricates_submitted_messages_or_recovery() -> None:
    source = replace(initial(), submitted_messages=None)
    result = preparing.run(source)
    assert result.submitted_messages is None and result.response is None


@pytest.mark.parametrize(
    ("envelope", "body", "reason"),
    [
        ("json", None, "not_captured"),
        ("sse", None, "not_captured"),
        ("sse", b'data: {"delta":"grant-"}\n\ndata: {"delta":"1"}\n\n', "stream_fragments"),
        ("json", b"\xffgrant-1", "non_utf8"),
    ],
)
def test_omissions_are_explicit_and_selected_content_is_independent(
    envelope: Literal["json", "sse"],
    body: bytes | None,
    reason: str,
) -> None:
    source = recovered(initial(envelope=envelope), body=body, content="grant-1", admitted=True)
    result = preparing.run(source)
    assert result.response is not None
    assert result.response.body is None and result.response.body_omission == reason
    assert result.response.content == "[REDACTED]" and result.response.admitted
    assert (
        result.response.dispatched and result.response.closed and not result.response.close_failed
    )


def test_empty_capture_and_content_are_not_missing_capture_or_extraction() -> None:
    result = preparing.run(recovered(initial(), body=b"", content="", admitted=True))
    assert result.response is not None
    assert result.response.body == result.response.content == ""
    assert result.response.body_omission == "none" and result.response.admitted


def failures() -> list[tuple[Failure, str]]:
    captured = CapturedResponse(StatusCode(200), (), DecodedBytes(b"grant-1"))
    selected = ExtractedResponse(
        ProviderContent("grant-1"),
        UsageDocument({"token": "candidate-secret"}),
        TokenCount(100),
        TokenCount(200),
    )
    schema = decode_schema({})
    return [
        (TransportFailure("request"), "transport"),
        (TransportFailure("timeout"), "transport"),
        (NativeTimeoutFailure("capture"), "native_timeout"),
        (StatusFailure(StatusCode(401)), "status"),
        (CaptureLimitError(ByteCount(999)), "capture"),
        (EnvelopeError("json"), "envelope"),
        (ExtractionError("missing_key"), "extraction"),
        (ExtractionError("internal"), "internal"),
        (ContentError("json"), "content"),
        (RootShapeError(), "content"),
        (ValueValidationError("type", ()), "schema"),
        (InternalFailure("materialize"), "internal"),
        (CaptureResultError(httpx.Response(200), (b"grant-1",), ByteCount(7)), "internal"),
        (
            EnvelopeResultError(
                EnvelopeInput(captured, "json"), JsonEnvelope({"secret": "grant-1"}), None
            ),
            "internal",
        ),
        (
            ExtractionResultError(
                ExtractionInput(ProviderId("fixture"), JsonEnvelope({})), selected
            ),
            "internal",
        ),
        (
            AdmissionResultError(
                AdmissionInput(DecodedJson({"secret": "grant-1"}), schema, "object"), None
            ),
            "internal",
        ),
        (ValueResultError(ValueInput("grant-1", schema)), "internal"),
    ]


@pytest.mark.parametrize(("failure", "expected"), failures())
def test_closed_failure_classification_never_promotes_private_error_candidates(
    failure: Failure,
    expected: str,
) -> None:
    result = preparing.run(recovered(initial(), body=None, failure=failure))
    assert result.response is not None
    assert result.response.failure_kind == expected
    assert result.response.body is None and result.response.body_omission == "not_captured"
    assert result.response.content is None and not result.response.admitted
    assert result.response.usage is None
    assert result.response.cache_hit_tokens is None and result.response.cache_miss_tokens is None
    if isinstance(failure, (EnvelopeError, ExtractionError, ContentError, ValueValidationError)):
        assert result.response.failure_code == failure.code
    else:
        assert result.response.failure_code is None
    assert "grant-1" not in repr(result) and "grant-1" not in repr(result.response)


def test_failure_is_never_formatted_and_confirmed_fields_survive_internal_failure() -> None:
    class UnprintableError(ExtractionError):
        def __str__(self) -> str:
            raise AssertionError("Do not format private exceptions")

        def __repr__(self) -> str:
            raise AssertionError("Do not repr private exceptions")

    source = recovered(
        initial(), body=b"grant-1", content="grant-1", failure=UnprintableError("internal")
    )
    result = preparing.run(source)
    assert result.response is not None and result.response.failure_kind == "internal"
    assert result.response.content == "[REDACTED]" and result.response.body == "[REDACTED]"


def test_deep_wire_and_unchanged_embedded_body_do_not_add_recursive_narrowing_limit() -> None:
    nested: JsonValue = "grant-1"
    for _ in range(600):
        nested = [nested]
    raw = "[" * 600 + "0" + "]" * 600
    result = preparing.run(recovered(initial(body={"nested": nested}), body=raw.encode()))
    value = result.request.body["nested"]
    for _ in range(600):
        assert isinstance(value, list) and len(value) == 1
        value = value[0]
    assert value == "[REDACTED]"
    assert result.response is not None and result.response.body == raw


def test_cycles_fail_closed_but_shared_acyclic_wire_containers_are_detached() -> None:
    cyclic: dict[str, JsonValue] = {}
    cyclic["self"] = cyclic
    pipe = Pipe.get(initial(body=cyclic))
    with pytest.raises(RuntimeError, match="^Evidence wire JSON must be acyclic$"):
        pipe.project()
    assert pipe.container.record is None and pipe.container.sanitized is None
    shared: list[JsonValue] = ["grant-1"]
    result = preparing.run(initial(body={"a": shared, "b": shared}))
    assert result.request.body == {"a": ["[REDACTED]"], "b": ["[REDACTED]"]}
    assert result.request.body["a"] is not result.request.body["b"]


def test_serialization_failure_cannot_return_unsafe_original_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipe = Pipe.get(recovered(initial(secrets=()), body=b'{"token":"grant-1"}')).project()

    def broken(value: JsonValue, *, ensure_ascii: bool) -> str:
        raise RecursionError("grant-1")

    monkeypatch.setattr(json, "dumps", broken)
    with pytest.raises(RuntimeError, match="^Evidence JSON serialization failed$") as failed:
        pipe.sanitize()
    assert "grant-1" not in str(failed.value) and pipe.container.sanitized is None


def test_embedded_decoder_failure_is_not_an_unsafe_unchanged_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipe = Pipe.get(recovered(initial(), body=b'{"token":"grant-1"}')).project()

    def broken(
        value: str,
        *,
        object_pairs_hook: Callable[[list[tuple[str, object]]], dict[str, object]],
    ) -> object:
        raise RecursionError("grant-1")

    monkeypatch.setattr(json, "loads", broken)
    with pytest.raises(RuntimeError, match="^Evidence embedded JSON decoding failed$"):
        pipe.sanitize()
    assert pipe.container.sanitized is None


def test_unknown_embedded_library_shape_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    pipe = Pipe.get(initial(body={"text": "{}"})).project()

    def wrong(
        value: str,
        *,
        object_pairs_hook: Callable[[list[tuple[str, object]]], dict[str, object]],
    ) -> object:
        return object()

    monkeypatch.setattr(json, "loads", wrong)
    with pytest.raises(RuntimeError, match="^Evidence decoder returned an unsupported value$"):
        pipe.sanitize()
    assert pipe.container.sanitized is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"outer":{"token":"unknown-secret"},"outer":{}}', '{"outer": {}}'),
        ('{"token":"unknown-secret","token":"[REDACTED]"}', '{"token": "[REDACTED]"}'),
        ('[{"x":{"password":"unknown-secret"},"x":7}]', '[{"x": 7}]'),
    ],
)
def test_duplicate_key_canonicalization_is_only_for_evidence(raw: str, expected: str) -> None:
    source = recovered(initial(body={"text": raw}, secrets=()), body=raw.encode(), content=raw)
    result = preparing.run(source)
    assert result.request.body == {"text": expected}
    assert result.response is not None
    assert result.response.body == expected and result.response.content == expected
    assert "unknown-secret" not in expected
    assert source.request.body == {"text": raw}
    assert source.recovery is not None and source.recovery.captured is not None
    assert source.recovery.captured.body == raw.encode()
    assert source.recovery.extracted is not None and source.recovery.extracted.content == raw


@pytest.mark.parametrize("secret", ["REDACTED", "[REDACTED]", "[", "ED"])
def test_marker_collision_uses_empty_replacement(secret: str) -> None:
    result = preparing.run(
        initial(body={"token": "unregistered", "text": secret}, secrets=(secret,))
    )
    assert result.request.body == {"token": "", "text": ""}


def test_secret_encoding_failure_is_fixed_and_publishes_nothing() -> None:
    pipe = Pipe.get(initial(secrets=("private-\ud800",))).project()
    with pytest.raises(RuntimeError, match="^Evidence secret encoding failed$") as failed:
        pipe.sanitize()
    assert "private" not in str(failed.value) and failed.value.__suppress_context__
    assert pipe.container.sanitized is None


def test_pipeline_preconditions_fail_without_publishing_partial_evidence() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="projection requires"):
        pipe.project()
    with pytest.raises(RuntimeError, match="sanitization requires"):
        pipe.sanitize()
    with pytest.raises(RuntimeError, match="not been sanitized"):
        pipe.materialize()
    assert pipe.container.record is None and pipe.container.sanitized is None
