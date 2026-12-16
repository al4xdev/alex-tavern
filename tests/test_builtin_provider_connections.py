"""Coordinator source-backed rehearsals, repeated with actual provider leaves after integration."""

import json
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Literal
from urllib.parse import urlsplit

import httpx
import pytest
from test_application_settings_connections import prepare as application
from test_llm_exchange_connections import Bytes

from backend_logic.llm.call.contracts import CallError, Fresh, Input, Observation, Recorded
from backend_logic.llm.call.run import run
from backend_logic.llm.credentials.contracts import Credentials
from backend_logic.llm.estimate.contracts import CharacterCount, EstimatedTokens, PromptEstimate
from backend_logic.llm.evidence.contracts import SanitizedRecord, SchemaEvidence
from backend_logic.llm.providers.chat.response.pipeline import Pipe as ResponsePipe
from backend_logic.llm.providers.deepseek.definition import Extension as DeepSeekExtension
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.deepseek.prepare.pipeline import Pipe as DeepSeekPipe
from backend_logic.llm.providers.endpoint.contracts import EndpointError
from backend_logic.llm.providers.endpoint.pipeline import Pipe as EndpointPipe
from backend_logic.llm.providers.llama_cpp.definition import Extension as LlamaExtension
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.providers.llama_cpp.prepare.pipeline import Pipe as LlamaPipe
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    JsonObject,
    JsonSchema,
    Message,
    PreparedRequest,
    ResponseContract,
    SchemaName,
    Text,
)
from backend_logic.llm.request.contracts import Fresh as FreshRequest
from backend_logic.llm.request.prepare.run import run as prepare_request
from backend_logic.llm.response.extract.contracts import ProviderContent, UsageDocument
from backend_logic.llm.structured.schema.contracts import SchemaDocument
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.target.contracts import (
    ApiBase,
    EffectiveTarget,
    ModelName,
    TargetConfiguration,
)
from backend_logic.llm.target.contracts import Input as TargetInput
from backend_logic.llm.target.run import run as target
from backend_logic.llm.transport.envelope.contracts import JsonEnvelope
from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.request.run import run as request_defaults
from backend_logic.runtime.config.providers.admit.contracts import Input as ConfigInput
from backend_logic.runtime.config.providers.admit.run import run as admit_provider
from backend_logic.runtime.config.providers.contracts import (
    ProviderSettings,
    SecretName,
    TokenCount,
)
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue

type Kind = Literal["deepseek", "llama_cpp"]
type Mode = Literal["text", "object", "schema"]


@dataclass
class Fixture:
    provider: DeepSeek | Llama
    mode: Mode
    thinking: bool
    schema: SchemaDocument
    response: ResponseContract
    declared: tuple[Message, ...]
    instructed: tuple[Message, ...]
    effective: tuple[Message, ...]
    output: TokenCount
    body: dict[str, JsonValue]
    envelope: dict[str, JsonValue]
    model: ModelName
    base: ApiBase
    content: str
    usage: UsageDocument
    hit: TokenCount
    miss: TokenCount


def fixture(kind: Kind, mode: Mode, thinking: bool) -> Fixture:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    schema = SchemaDocument(
        {
            "type": "object",
            "properties": {"speech": {"type": "string", "description": "ação"}},
            "required": ["speech"],
            "additionalProperties": False,
        }
    )
    response: ResponseContract = Text() if mode == "text" else JsonObject()
    if mode == "schema":
        response = JsonSchema(SchemaName("speech"), decode_schema(schema))
    declared = (Message("system", "Context only"), Message("user", "Visible."))
    instruction = (
        "Context only\n- Do not use Unicode em dash (U+2014) or en dash (U+2013) "
        "anywhere in your writing; use commas, periods, or parentheses instead."
    )
    instructed = (Message("system", instruction), declared[1])
    effective = instructed
    model = ModelName("deepseek-v4-pro" if kind == "deepseek" else "fixture-model")
    base = ApiBase(
        "https://api.deepseek.com/v1" if kind == "deepseek" else "http://127.0.0.1:9999/v1"
    )
    output = TokenCount(8192 if kind == "deepseek" and thinking else 32)
    if kind == "deepseek" and mode == "schema":
        # Authored from source deepseek83–97, not produced by the new adapter under test.
        suffix = (
            "Return only one JSON object that conforms exactly to this JSON Schema. "
            "Do not add markdown or keys outside the schema:\n"
            '{"type":"object","properties":{"speech":{"type":"string","description":"ação"}},'
            '"required":["speech"],"additionalProperties":false}'
        )
        effective = (Message("system", instruction + "\n\n" + suffix), declared[1])
    wire_messages: list[JsonValue] = [
        {"role": message.role, "content": message.content} for message in effective
    ]
    body: dict[str, JsonValue] = {
        "model": model,
        "messages": wire_messages,
        "max_tokens": output,
        "stream": False,
    }
    if kind == "llama_cpp":
        body["cache_prompt"] = True
    if mode != "text":
        body["response_format"] = {"type": "json_object"}
        if kind == "llama_cpp" and mode == "schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "speech", "schema": schema},
            }
    if kind == "deepseek":
        body["thinking"] = {"type": "enabled" if thinking else "disabled"}
        if thinking:
            body["reasoning_effort"] = "low"
    usage = UsageDocument(
        {
            "prompt_cache_hit_tokens": 7,
            "prompt_cache_miss_tokens": 11,
            "prompt_tokens": 20,
            "prompt_tokens_details": {"cached_tokens": 3},
            "fixture_extra": "preserved",
        }
    )
    content = "" if mode == "text" else '{"speech":"ok"}'
    envelope: dict[str, JsonValue] = {
        "choices": [
            {
                "message": {"content": content, "refusal": "ignored-by-source"},
                "finish_reason": "length",
            },
            {"message": {"content": "not-selected"}},
        ],
        "usage": usage,
        "diagnostic": "fixture-api-key",
    }
    return Fixture(
        provider,
        mode,
        thinking,
        schema,
        response,
        declared,
        instructed,
        effective,
        output,
        body,
        envelope,
        model,
        base,
        content,
        usage,
        TokenCount(7 if kind == "deepseek" else 3),
        TokenCount(11 if kind == "deepseek" else 17),
    )


def finite_leaves(monkeypatch: pytest.MonkeyPatch, case: Fixture) -> None:
    def parse(pipe: EndpointPipe) -> EndpointPipe:
        initial = pipe.container.input
        assert initial is not None
        allowed = (
            "https://api.deepseek.com",
            "https://api.deepseek.com/v1",
            "http://localhost:8888/v1",
            "http://127.0.0.1:9999/v1",
        )
        if initial.api_base not in allowed:
            raise EndpointError()
        pipe.container.parsed = urlsplit(initial.api_base)
        pipe.container.transport_host = pipe.container.parsed.hostname
        pipe.container.relative = False
        return pipe

    def host(pipe: EndpointPipe) -> EndpointPipe:
        assert pipe.container.parsed is not None and pipe.container.relative is False
        assert pipe.container.transport_host == pipe.container.parsed.hostname
        pipe.container.admitted = True
        return pipe

    def defaults(provider: DeepSeek | Llama) -> JsonValue:
        assert provider.name == case.provider.name
        document: dict[str, JsonValue] = {
            "api_base": "https://api.deepseek.com"
            if isinstance(provider, DeepSeek)
            else "http://localhost:8888/v1",
            "model": "deepseek-v4-flash" if isinstance(provider, DeepSeek) else "",
            "context_max": 524288 if isinstance(provider, DeepSeek) else 98304,
            "max_tokens_narrator": 24576,
            "narrator_min_words": 150,
            "character_max_sentences": 3,
            "max_tokens_character": 12288,
            "summarizer_max_tokens": 2048,
            "llm_timeout_seconds": 60.0,
        }
        if isinstance(provider, DeepSeek):
            document.update({"api_key": "", "thinking_enabled": True})
        return document

    def extension(
        provider: DeepSeek | Llama, document: dict[str, JsonValue], *, common: ProviderSettings
    ) -> DeepSeekExtension | LlamaExtension:
        assert common.context_max >= 98304 and provider.name == case.provider.name
        if isinstance(provider, DeepSeek):
            assert document["thinking_enabled"] is True
            return DeepSeekExtension()
        return LlamaExtension()

    def adapt(pipe: DeepSeekPipe | LlamaPipe) -> DeepSeekPipe | LlamaPipe:
        item = pipe.container.input
        assert item is not None and item.target.provider == case.provider.name
        assert item.messages == case.instructed and item.output_tokens == 32
        assert item.target.model == case.model and item.target.thinking_enabled is case.thinking
        if case.mode == "schema":
            assert isinstance(item.response, JsonSchema), "Finite fixture is the named core form"
            assert item.schema_envelope == {"name": "speech", "schema": case.schema}
        else:
            assert item.schema_envelope is None
        pipe.container.messages = case.effective
        format_value = case.body.get("response_format")
        assert format_value is None or isinstance(format_value, dict)
        pipe.container.response_format = deepcopy(format_value)
        pipe.container.output_tokens = case.output
        pipe.container.adapted = True
        return pipe

    def destination(pipe: DeepSeekPipe | LlamaPipe) -> DeepSeekPipe | LlamaPipe:
        item = pipe.container.input
        assert item is not None and pipe.container.adapted
        case.provider.validate_endpoint(item.target.api_base)
        pipe.container.destination = AbsoluteEndpoint(str(case.base) + "/chat/completions")
        return pipe

    def verify(
        provider: DeepSeek | Llama, prepared: PreparedRequest, *, target: EffectiveTarget
    ) -> None:
        assert target.provider == provider.name == case.provider.name
        assert prepared.target == target and prepared.effective_messages == case.effective
        assert prepared.body == case.body and prepared.output_tokens == case.output
        assert prepared.destination == AbsoluteEndpoint(str(case.base) + "/chat/completions")
        assert prepared.envelope == "json"

    async def resolve(
        provider: DeepSeek | Llama,
        initial: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        assert rejected is None and not client.is_closed
        assert initial.target.provider == provider.name
        assert initial.settings.model == initial.target.model == case.model
        assert initial.settings.api_base == initial.target.api_base == case.base
        assert initial.configured_extension.thinking_enabled is isinstance(provider, DeepSeek)
        if isinstance(provider, DeepSeek):
            key = initial.secrets[SecretName("api_key")].value
            return Credentials({"Authorization": f"Bearer {key}"}, (key,), False)
        return Credentials({}, (), False)

    def content(pipe: ResponsePipe) -> ResponsePipe:
        item = pipe.container.input
        assert item is not None and item.cache == case.provider.name
        assert isinstance(item.envelope, JsonEnvelope) and item.envelope.value == case.envelope
        pipe.container.document = item.envelope.value
        pipe.container.content = ProviderContent(case.content)
        return pipe

    def usage(pipe: ResponsePipe) -> ResponsePipe:
        assert pipe.container.document == case.envelope and pipe.container.content == case.content
        pipe.container.usage = deepcopy(case.usage)
        pipe.container.usage_read = True
        return pipe

    def cache(pipe: ResponsePipe) -> ResponsePipe:
        assert pipe.container.usage_read and pipe.container.usage == case.usage
        pipe.container.cache_hit, pipe.container.cache_miss = case.hit, case.miss
        pipe.container.metrics_read = True
        return pipe

    monkeypatch.setattr(EndpointPipe, "parse_url", parse)
    monkeypatch.setattr(EndpointPipe, "admit_host", host)
    for provider_type in (DeepSeek, Llama):
        monkeypatch.setattr(provider_type, "default_document", defaults)
        monkeypatch.setattr(provider_type, "admit_extension", extension)
        monkeypatch.setattr(provider_type, "verify", verify)
        monkeypatch.setattr(provider_type, "resolve", resolve)
    for pipe_type in (DeepSeekPipe, LlamaPipe):
        monkeypatch.setattr(pipe_type, "adapt_semantics", adapt)
        monkeypatch.setattr(pipe_type, "select_destination", destination)
    monkeypatch.setattr(ResponsePipe, "read_content", content)
    monkeypatch.setattr(ResponsePipe, "read_usage", usage)
    monkeypatch.setattr(ResponsePipe, "read_cache", cache)


def initial(case: Fixture) -> Input:
    document = case.provider.default_document()
    assert isinstance(document, dict)
    if isinstance(case.provider, DeepSeek):
        document["api_key"] = "fixture-api-key"
    record = admit_provider(ConfigInput(case.provider.name, document), spec=case.provider)
    defaults = request_defaults(ActiveConfiguration(application("configured").expected, record))
    return Input(
        TargetInput(defaults, case.model, case.base, case.thinking),
        Fresh(case.declared, case.response, TokenCount(32), ""),
        Observation(SessionId("provider-rehearsal"), 4, "director", "", None),
        0,
    )


@dataclass
class Sink:
    events: list[SanitizedRecord] = field(default_factory=list)

    async def append(self, session_id: SessionId, record: SanitizedRecord) -> None:
        assert session_id == "provider-rehearsal"
        self.events.append(record)


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("mode", ["text", "object", "schema"])
@pytest.mark.parametrize("thinking", [False, True])
async def test_builtin_bindings_cross_config_target_request_call_and_evidence(
    monkeypatch: pytest.MonkeyPatch, finite: bool, kind: Kind, mode: Mode, thinking: bool
) -> None:
    case = fixture(kind, mode, thinking)
    if finite:
        finite_leaves(monkeypatch, case)
    item, sink = initial(case), Sink()
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert [event.phase for event in sink.events] == ["pre_credentials", "pre_dispatch"]
        requests.append(request)
        assert request.url == str(case.base) + "/chat/completions"
        assert (
            request.content
            == json.dumps(case.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        if kind == "deepseek":
            assert request.headers["authorization"] == "Bearer fixture-api-key"
        else:
            assert "authorization" not in request.headers
        return httpx.Response(200, stream=Bytes(json.dumps(case.envelope).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await run(
            item,
            registry=Registry((case.provider,)),
            client=client,
            sink=sink,
        )
    assert len(requests) == result.recovery.attempt_count == 1
    assert result.exchange.extracted.content == case.content
    assert result.exchange.extracted.cache_hit_tokens == case.hit
    assert result.exchange.extracted.cache_miss_tokens == case.miss
    assert result.exchange.extracted.usage == case.usage
    record = sink.events[-1]
    assert record.phase == "post_dispatch" and record.submitted_messages == case.declared
    assert record.request.body == case.body
    # Fixture-authored effective contents; native schema outside messages is excluded.
    characters = sum(len(message.content) for message in case.effective)
    assert record.input_estimate == PromptEstimate(
        CharacterCount(characters), EstimatedTokens(characters // 4)
    )
    assert record.response is not None and record.response.admitted
    if kind == "deepseek":
        assert record.response.body is not None and "fixture-api-key" not in record.response.body
    if mode == "schema":
        assert isinstance(record.request.response, SchemaEvidence)
        assert record.request.response.definition == case.schema
    assert item.target.defaults.provider.settings.model != case.model


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
async def test_bad_effective_endpoint_fails_before_credential_or_journal(
    monkeypatch: pytest.MonkeyPatch, finite: bool, kind: Kind
) -> None:
    case = fixture(kind, "object", False)
    if finite:
        finite_leaves(monkeypatch, case)
    item, sink = initial(case), Sink()
    item.target.api_base = ApiBase("https://outside.invalid")

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("Rejected endpoint may not enter transport")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(CallError) as failed:
            await run(
                item,
                registry=Registry((case.provider,)),
                client=client,
                sink=sink,
            )
    assert sink.events == [] and failed.value.recovery.authorizations == ()


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
async def test_recorded_binding_uses_prepared_wire_without_second_adaptation(
    monkeypatch: pytest.MonkeyPatch, finite: bool, kind: Kind
) -> None:
    case = fixture(kind, "schema", False)
    if finite:
        finite_leaves(monkeypatch, case)
    item, sink = initial(case), Sink()
    configuration = target(item.target, policy=case.provider)
    archived = prepare_request(
        FreshRequest(configuration.target, case.declared, case.response, TokenCount(32), ""),
        adapter=case.provider,
    )
    item = replace(item, request=Recorded(archived.request, archived.response))

    def no_adaptation(provider: DeepSeek | Llama, initial: AdapterInput) -> PreparedRequest:
        raise AssertionError("Recorded must not adapt again")

    monkeypatch.setattr(type(case.provider), "prepare", no_adaptation)

    def handle(request: httpx.Request) -> httpx.Response:
        assert (
            request.content
            == json.dumps(case.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        return httpx.Response(200, stream=Bytes(json.dumps(case.envelope).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await run(
            item,
            registry=Registry((case.provider,)),
            client=client,
            sink=sink,
        )
    assert result.exchange.extracted.content == case.content
    assert all(event.submitted_messages is None for event in sink.events)
