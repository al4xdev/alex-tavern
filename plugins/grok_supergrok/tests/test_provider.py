"""The SuperGrok provider ports: config, Responses preparation, extraction, resolution."""

import asyncio
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.grok_supergrok import Provider
from backend_logic.extensions.grok_supergrok.contracts import (
    CATALOG_ENDPOINT,
    TOKEN_ENDPOINT,
    Tokens,
)
from backend_logic.extensions.grok_supergrok.oauth import store
from backend_logic.extensions.grok_supergrok.oauth.manager import OAuthManager
from xai_fakes import FakeXai, grant

from backend_logic.llm.credentials.contracts import CredentialRejectedError, ResolutionError
from backend_logic.llm.providers.endpoint.contracts import EndpointError
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    Fresh,
    JsonObject,
    JsonSchema,
    Message,
    PreparationError,
    PreparedRequest,
    RequestBody,
    ResponseContract,
    SchemaName,
    Text,
)
from backend_logic.llm.request.prepare.run import run as prepare
from backend_logic.llm.response.extract.contracts import ExtractionError
from backend_logic.llm.structured.schema.contracts import SchemaDocument
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.target.contracts import (
    ApiBase,
    EffectiveTarget,
    ModelName,
    TargetConfiguration,
)
from backend_logic.llm.transport.envelope.contracts import (
    DoneSignal,
    Event,
    EventName,
    JsonEnvelope,
    SseEnvelope,
)
from backend_logic.runtime.config.application.contracts import (
    ApplicationSettings,
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    Probability,
    RecentTurnCount,
    StoryDirection,
    ThresholdPercent,
)
from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderSettings,
    SentenceCount,
    TimeoutSeconds,
    TokenCount,
    WordCount,
)
from backend_logic.storage.files import JsonValue

MODEL = ModelName("grok-4.20-0309-non-reasoning")
TARGET = EffectiveTarget(ProviderId("grok_supergrok"), MODEL, ApiBase("https://api.x.ai/v1"), False)
SCHEMA = SchemaDocument(
    {
        "type": "object",
        "properties": {"speech": {"type": "string"}},
        "required": ["speech"],
        "additionalProperties": False,
    }
)
MESSAGES = (Message("system", "Context only"), Message("user", "Visible."))


def prepared(response: ResponseContract, target: EffectiveTarget = TARGET) -> PreparedRequest:
    fresh = Fresh(target, MESSAGES, response, TokenCount(64), "English")
    return prepare(fresh, adapter=Provider()).request


def test_schema_request_is_a_strict_responses_body_with_effective_messages() -> None:
    request = prepared(JsonSchema(SchemaName("speech"), decode_schema(SCHEMA)))
    body = request.body
    assert request.destination == AbsoluteEndpoint("https://api.x.ai/v1/responses")
    assert set(body) == {"model", "input", "max_output_tokens", "stream", "store", "text"}
    assert body["model"] == MODEL
    assert body["max_output_tokens"] == 64 and request.output_tokens == 64
    assert body["stream"] is False and body["store"] is False
    assert body["text"] == {
        "format": {"type": "json_schema", "name": "speech", "schema": SCHEMA, "strict": True}
    }
    first = request.effective_messages[0]
    assert isinstance(first, Message) and "Always respond and write in English." in first.content
    assert body["input"] == [
        {"role": message.role, "content": message.content}
        for message in request.effective_messages
        if isinstance(message, Message)
    ]
    assert request.envelope == "json"


def test_object_and_text_formats() -> None:
    assert prepared(JsonObject()).body["text"] == {"format": {"type": "json_object"}}
    assert "text" not in prepared(Text()).body


@pytest.mark.parametrize(
    "target", [replace(TARGET, thinking_enabled=True), replace(TARGET, model=ModelName(""))]
)
def test_reasoning_and_missing_model_are_refused(target: EffectiveTarget) -> None:
    with pytest.raises(PreparationError):
        prepared(JsonObject(), target)


@pytest.mark.parametrize(
    "change",
    [
        {"stream": True},
        {"store": True},
        {"max_output_tokens": 65},
        {"model": "other"},
        {"messages": []},
        {"text": {"format": {"type": "json_schema"}}},
    ],
)
def test_verification_rejects_a_tampered_recorded_body(change: dict[str, JsonValue]) -> None:
    request = prepared(JsonObject())
    tampered = replace(request, body=RequestBody({**request.body, **change}))
    Provider().verify(request, target=TARGET)
    with pytest.raises(PreparationError):
        Provider().verify(tampered, target=TARGET)


def test_config_ports_have_no_secret_and_a_fixed_endpoint() -> None:
    provider = Provider()
    assert provider.secret_fields == () and provider.requires_secret_when_active is False
    assert provider.model_required is False
    document = provider.default_document()
    assert isinstance(document, dict) and "api_key" not in document
    provider.validate_endpoint("https://api.x.ai/v1/")
    for base in ("https://api.x.ai", "http://api.x.ai/v1", "https://cli-chat-proxy.grok.com/v1"):
        with pytest.raises(EndpointError):
            provider.validate_endpoint(base)
    common = ProviderSettings(
        "https://api.x.ai/v1",
        "",
        TokenCount(1),
        TokenCount(1),
        TokenCount(1),
        WordCount(1),
        SentenceCount(1),
        TokenCount(1),
        TimeoutSeconds(1.0),
    )
    assert provider.admit_extension({}, common=common).encode_fields() == {
        "thinking_enabled": False
    }
    with pytest.raises(ConfigError):
        provider.admit_extension({"thinking_enabled": True}, common=common)


def completed(*items: JsonValue, usage: JsonValue = None) -> JsonEnvelope:
    document: dict[str, JsonValue] = {"status": "completed", "output": list(items)}
    if usage is not None:
        document["usage"] = usage
    return JsonEnvelope(document)


def message(*texts: str, status: str = "completed") -> JsonValue:
    return {
        "type": "message",
        "role": "assistant",
        "status": status,
        "content": [{"type": "output_text", "text": text} for text in texts],
    }


def test_extraction_keeps_final_text_only() -> None:
    usage: JsonValue = {"input_tokens": 3, "output_tokens": 2}
    extracted = Provider().extract(
        completed({"type": "reasoning", "summary": []}, message('{"a"', ": 1}"), usage=usage)
    )
    assert extracted.content == '{"a": 1}'
    assert extracted.usage == usage
    assert extracted.cache_hit_tokens is None and extracted.cache_miss_tokens is None


@pytest.mark.parametrize(
    "envelope",
    [
        JsonEnvelope({"status": "incomplete", "output": [message("x")]}),
        JsonEnvelope({"status": "completed", "error": {"code": "x"}, "output": [message("x")]}),
        JsonEnvelope({"status": "completed", "incomplete_details": {}, "output": []}),
        completed(message("x", status="in_progress")),
        completed(
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "refusal", "refusal": "no"}],
            }
        ),
        completed({"type": "function_call"}),
        completed(message("  ")),
        completed(),
        JsonEnvelope([]),
        SseEnvelope((Event(EventName("message"), DoneSignal()),)),
    ],
)
def test_extraction_failures_are_terminal(envelope: JsonEnvelope | SseEnvelope) -> None:
    with pytest.raises(ExtractionError) as error:
        Provider().extract(envelope)
    assert error.value.code == "invalid_envelope"


def configuration(target: EffectiveTarget = TARGET) -> TargetConfiguration:
    settings = ProviderSettings(
        target.api_base,
        target.model,
        TokenCount(131072),
        TokenCount(8192),
        TokenCount(4096),
        WordCount(150),
        SentenceCount(3),
        TokenCount(2048),
        TimeoutSeconds(120.0),
    )
    application = ApplicationSettings(
        "English",
        CompactionPolicy(RecentTurnCount(4), False, ThresholdPercent(80)),
        AutoEventPolicy(False, Probability(0.0), Probability(0.0), Probability(0.0)),
        AutonomousBeatLimit(1),
        StoryDirection(False, False),
    )
    extension = Provider().admit_extension({}, common=settings)
    return TargetConfiguration(target, application, settings, {}, extension)


def provider_for(path: Path, xai: FakeXai) -> Provider:
    manager = OAuthManager(path, client_factory=xai.client, clock=lambda: 1000.0)

    def source() -> OAuthManager:
        return manager

    return Provider(source)


def test_resolution_requires_a_catalog_model_and_reports_every_secret(tmp_path: Path) -> None:
    path = tmp_path / "oauth.json"
    store.persist(path, Tokens("access-1", "refresh-1", 5000.0, 4000.0))
    xai = FakeXai()
    provider = provider_for(path, xai)

    async def work() -> None:
        async with xai.client() as client:
            credentials = await provider.resolve(configuration(), client=client, rejected=None)
            assert credentials.headers == {"Authorization": "Bearer access-1"}
            assert credentials.sensitive_values == ("access-1", "refresh-1")
            assert credentials.refreshable is True
            assert "access-1" not in repr(credentials)
            unknown = configuration(replace(TARGET, model=ModelName("grok-unlisted")))
            with pytest.raises(ResolutionError):
                await provider.resolve(unknown, client=client, rejected=None)

    asyncio.run(work())


def test_catalog_401_spends_the_calls_single_recovery_then_rotates(tmp_path: Path) -> None:
    path = tmp_path / "oauth.json"
    store.persist(path, Tokens("access-1", "refresh-1", 5000.0, 4000.0))
    xai = FakeXai()
    xai.script(CATALOG_ENDPOINT, (401, {}), (200, {"data": [{"id": MODEL}]}))
    xai.script(TOKEN_ENDPOINT, (200, grant("access-2", "refresh-2")))
    provider = provider_for(path, xai)

    async def work() -> None:
        async with xai.client() as client:
            with pytest.raises(CredentialRejectedError) as rejected:
                await provider.resolve(configuration(), client=client, rejected=None)
            material = rejected.value.credentials
            assert material.refreshable is True
            assert xai.posts(TOKEN_ENDPOINT) == []  # no hidden retry inside resolution
            renewed = await provider.resolve(configuration(), client=client, rejected=material)
        assert renewed.headers == {"Authorization": "Bearer access-2"}
        assert set(renewed.sensitive_values) >= {"access-1", "refresh-1", "access-2"}
        assert len(xai.posts(TOKEN_ENDPOINT)) == 1

    asyncio.run(work())


def test_disconnected_or_foreign_target_fails_with_a_fixed_error(tmp_path: Path) -> None:
    provider = provider_for(tmp_path / "oauth.json", FakeXai())

    async def work() -> None:
        async with httpx.AsyncClient() as client:
            for target in (TARGET, replace(TARGET, api_base=ApiBase("https://evil.example/v1"))):
                with pytest.raises(ResolutionError) as error:
                    await provider.resolve(configuration(target), client=client, rejected=None)
                assert str(error.value) == "Provider credential resolution failed"

    asyncio.run(work())
