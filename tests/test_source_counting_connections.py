"""Coordinator rehearsals: source estimation, ready-provider selection and advisory probe."""

import json
from dataclasses import dataclass, field, replace
from typing import Literal

import httpx
import pytest
from test_application_settings_connections import prepare as application
from test_llm_exchange_connections import Bytes

from backend_logic.llm.call.contracts import CallError, Fresh, Input, Observation
from backend_logic.llm.call.run import run as call
from backend_logic.llm.credentials.contracts import Credentials
from backend_logic.llm.estimate.contracts import CharacterCount, EstimatedTokens, PromptEstimate
from backend_logic.llm.estimate.pipeline import Pipe as EstimatePipe
from backend_logic.llm.evidence.contracts import SanitizedRecord
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.request.contracts import (
    JsonObject,
    JsonSchema,
    Message,
    ResponseContract,
    SchemaName,
    Text,
)
from backend_logic.llm.structured.schema.contracts import SchemaDocument
from backend_logic.llm.structured.schema.decode.run import run as schema
from backend_logic.llm.target.contracts import ApiBase, ModelName, TargetConfiguration
from backend_logic.llm.target.contracts import Input as TargetInput
from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.request.run import run as defaults
from backend_logic.runtime.config.application.contracts import ThresholdPercent
from backend_logic.runtime.config.providers.admit.contracts import Input as ConfigInput
from backend_logic.runtime.config.providers.admit.run import run as admit
from backend_logic.runtime.config.providers.contracts import ProviderId, SecretName, TokenCount
from backend_logic.runtime.providers.contracts import Provider, Registry
from backend_logic.runtime.providers.register.contracts import Input as RegisterInput
from backend_logic.runtime.providers.register.pipeline import Pipe as RegisterPipe
from backend_logic.runtime.providers.register.run import run as register
from backend_logic.runtime.providers.select.pipeline import Pipe as SelectPipe
from backend_logic.sessions.compaction.automatic.assess.contracts import Disabled, Measured
from backend_logic.sessions.compaction.automatic.assess.contracts import Input as AssessmentInput
from backend_logic.sessions.compaction.automatic.assess.pipeline import Pipe as AssessmentPipe
from backend_logic.sessions.compaction.automatic.assess.run import run as assess
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue

type Mode = Literal["text", "object", "schema"]


def source_input(provider: DeepSeek | Llama, mode: Mode) -> tuple[Input, tuple[Message, ...]]:
    document = provider.default_document()
    assert isinstance(document, dict)
    document["context_max"] = (
        8  # Deliberately below effective prompt/output: source has no gateway gate.
    )
    if isinstance(provider, DeepSeek):
        document["api_key"] = "fixture-key"
    record = admit(ConfigInput(provider.name, document), spec=provider)
    response: ResponseContract = Text() if mode == "text" else JsonObject()
    if mode == "schema":
        response = JsonSchema(SchemaName("result"), schema(SchemaDocument({"type": "object"})))
    submitted = (Message("system", "Context"), Message("user", "ação"))
    first = (
        "Context\n- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere "
        "in your writing; use commas, periods, or parentheses instead."
    )
    if mode == "schema" and isinstance(provider, DeepSeek):
        first += (
            "\n\nReturn only one JSON object that conforms exactly to this JSON Schema. "
            'Do not add markdown or keys outside the schema:\n{"type":"object"}'
        )
    effective = (Message("system", first), submitted[1])
    item = Input(
        TargetInput(
            defaults(ActiveConfiguration(application("configured").expected, record)),
            ModelName("outside-catalog"),
            ApiBase(record.settings.api_base),
            True,
        ),
        Fresh(submitted, response, TokenCount(32), ""),
        Observation(SessionId("source-count"), 7, "director", "", None),
        0,
    )
    return item, effective


def finite_estimation(
    monkeypatch: pytest.MonkeyPatch, messages: tuple[Message, ...], expected: PromptEstimate
) -> None:
    def measure(pipe: EstimatePipe) -> EstimatePipe:
        assert pipe.container.messages == messages
        pipe.container.characters = expected.characters
        return pipe

    def approximate(pipe: EstimatePipe) -> EstimatePipe:
        assert pipe.container.characters == expected.characters
        pipe.container.tokens = expected.tokens
        return pipe

    monkeypatch.setattr(EstimatePipe, "measure", measure)
    monkeypatch.setattr(EstimatePipe, "approximate", approximate)


def finite_selection(
    monkeypatch: pytest.MonkeyPatch, registry: Registry, provider: Provider, events: list[str]
) -> None:
    def membership(pipe: SelectPipe) -> SelectPipe:
        item = pipe.container.input
        assert item is not None and item.name == provider.name
        assert item.registry.entries == registry.entries
        events.append("selection")
        pipe.container.admitted_entries = registry.entries
        return pipe

    def select(pipe: SelectPipe) -> SelectPipe:
        assert pipe.container.admitted_entries == registry.entries
        pipe.container.provider = provider
        return pipe

    monkeypatch.setattr(SelectPipe, "validate_membership", membership)
    monkeypatch.setattr(SelectPipe, "select", select)


@dataclass
class Sink:
    records: list[SanitizedRecord] = field(default_factory=list)

    async def append(self, session_id: SessionId, record: SanitizedRecord) -> None:
        assert session_id == "source-count"
        self.records.append(record)


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("mode", ["text", "object", "schema"])
@pytest.mark.parametrize("finite", [True, False])
async def test_effective_estimate_is_explicit_not_a_context_admission(
    monkeypatch: pytest.MonkeyPatch,
    kind: Literal["deepseek", "llama_cpp"],
    mode: Mode,
    finite: bool,
) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    item, effective = source_input(provider, mode)
    # Golden formula from source tokens6–8/debug_log369–370, not a provider tokenizer.
    characters = CharacterCount(len(effective[0].content) + 4)
    expected = PromptEstimate(characters, EstimatedTokens(characters // 4))
    registry, sink = Registry((provider,)), Sink()
    events: list[str] = []
    if finite:
        finite_selection(monkeypatch, registry, provider, events)
        finite_estimation(monkeypatch, effective, expected)
    requests: list[httpx.Request] = []

    def forbidden_default(owner: DeepSeek | Llama) -> JsonValue:
        raise AssertionError("Selection must not reload configuration defaults")

    monkeypatch.setattr(type(provider), "default_document", forbidden_default)
    assert registry.specifications().entries[0] is provider

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert [record.phase for record in sink.records] == ["pre_credentials", "pre_dispatch"]
        assert sink.records[0].input_estimate == expected
        assert sink.records[0].request.effective_messages == effective
        assert sink.records[0].request.model == "outside-catalog"
        assert sink.records[0].request.output_tokens == (8192 if kind == "deepseek" else 32)
        result: dict[str, JsonValue] = {
            "choices": [{"message": {"content": "" if mode == "text" else "{}"}}]
        }
        return httpx.Response(200, stream=Bytes(json.dumps(result).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await call(item, registry=registry, client=client, sink=sink)
    assert result.recovery.attempt_count == len(requests) == 1
    assert sink.records[-1].input_estimate.basis == "content_characters_div4"
    assert item.target.defaults.provider.settings.context_max == 8
    if finite:
        assert events == ["selection"]


@dataclass
class Probe:
    calls: int = 0

    def build(self) -> tuple[Message, ...]:
        self.calls += 1
        # Typed source probe BEFORE gateway decoration, no canonical state or ReaderState.
        return (Message("system", "abc"), Message("user", "de"))


def finite_assessment(monkeypatch: pytest.MonkeyPatch, item: AssessmentInput) -> None:
    def policy(pipe: AssessmentPipe) -> AssessmentPipe:
        assert pipe.container.input == item
        pipe.container.enabled = item.enabled
        return pipe

    def compare(pipe: AssessmentPipe) -> AssessmentPipe:
        assert pipe.container.estimate == PromptEstimate(CharacterCount(5), EstimatedTokens(1))
        assert item.output_tokens == 3
        threshold = TokenCount(4 if item.context_max == 5 else 8)
        pipe.container.output = Measured(
            pipe.container.estimate,
            item.output_tokens,
            EstimatedTokens(4),
            threshold,
            threshold == 4,
        )
        return pipe

    monkeypatch.setattr(AssessmentPipe, "select_policy", policy)
    monkeypatch.setattr(AssessmentPipe, "compare", compare)
    finite_estimation(
        monkeypatch,
        (Message("system", "abc"), Message("user", "de")),
        PromptEstimate(CharacterCount(5), EstimatedTokens(1)),
    )


@pytest.mark.parametrize("enabled,context", [(False, 0), (True, 5), (True, 10)])
@pytest.mark.parametrize("finite", [True, False])
def test_advisory_probe_is_lazy_and_threshold_equality_reaches(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, context: int, finite: bool
) -> None:
    item = AssessmentInput(enabled, TokenCount(context), TokenCount(3), ThresholdPercent(80))
    if finite:
        finite_assessment(monkeypatch, item)
    probe = Probe()
    result = assess(item, probe=probe)
    if not enabled:
        assert isinstance(result, Disabled) and probe.calls == 0
    else:
        assert isinstance(result, Measured) and probe.calls == 1
        assert result.prompt.tokens == 1  # sum first: (3+2)//4, not 3//4+2//4.
        assert result.estimated_context == 4 and result.reached is (context == 5)
        assert result.reserved_output == 3  # Not the gateway-adapted8192.


@pytest.mark.parametrize("finite", [True, False])
def test_register_replaces_without_mutating_prior_membership(
    monkeypatch: pytest.MonkeyPatch, finite: bool
) -> None:
    first, local, replacement = DeepSeek(), Llama(), DeepSeek()
    before = Registry((first, local))
    item = RegisterInput(before, replacement)
    if finite:

        def validate(pipe: RegisterPipe) -> RegisterPipe:
            assert pipe.container.input == item
            pipe.container.existing = before.entries
            pipe.container.name = ProviderId("deepseek")
            return pipe

        def install(pipe: RegisterPipe) -> RegisterPipe:
            assert pipe.container.existing == before.entries and pipe.container.name == "deepseek"
            pipe.container.output = Registry((replacement, local))
            return pipe

        monkeypatch.setattr(RegisterPipe, "validate_identities", validate)
        monkeypatch.setattr(RegisterPipe, "register", install)
    after = register(item)
    assert before.entries[0] is first and after.entries[0] is replacement
    assert after.entries[1] is local and after is not before
    assert after.specifications().entries[0] is replacement


async def test_registry_replacement_during_retry_affects_next_call_only() -> None:
    class Replacement(DeepSeek):
        async def resolve(
            self,
            initial: TargetConfiguration,
            *,
            client: httpx.AsyncClient,
            rejected: Credentials | None,
        ) -> Credentials:
            raise ValueError("replacement must not authorize the in-flight logical call")

    provider, replacement = DeepSeek(), Replacement()
    item, _ = source_input(provider, "object")
    item = replace(item, retries=1)
    original = Registry((provider,))
    current, sink = original, Sink()
    requests: list[httpx.Request] = []

    async def switch(seconds: float) -> None:
        nonlocal current
        assert seconds == 0.5 and len(requests) == 1
        current = register(RegisterInput(current, replacement))
        # Independent caller mutation cannot replace the detached effective authorization.
        item.target.defaults.provider.secrets[SecretName("api_key")].value = "switched-key"

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.headers["authorization"] == "Bearer fixture-key"
        body: dict[str, JsonValue] = {
            "choices": [{"message": {"content": "invalid" if len(requests) == 1 else "{}"}}]
        }
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await call(item, registry=current, client=client, sink=sink, sleep=switch)
        assert result.recovery.attempt_count == len(requests) == 2
        assert current.entries[0] is replacement and original.entries[0] is provider
        next_sink = Sink()
        with pytest.raises(CallError) as failed:
            await call(item, registry=current, client=client, sink=next_sink)
        assert len(requests) == 2 and len(failed.value.recovery.authorizations) == 1
        assert [record.phase for record in next_sink.records] == [
            "pre_credentials",
            "credentials_failed",
        ]
    assert len({record.input_estimate for record in sink.records}) == 1


async def test_local_empty_model_remains_explicit_not_a_catalog_default() -> None:
    provider = Llama()
    item, _ = source_input(provider, "object")
    item.target.defaults.provider.settings.model = "configured-model"
    item.target.model = ModelName("")
    sink = Sink()

    def handle(request: httpx.Request) -> httpx.Response:
        assert b'"model":""' in request.content
        assert b"configured-model" not in request.content
        body: dict[str, JsonValue] = {"choices": [{"message": {"content": "{}"}}]}
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await call(item, registry=Registry((provider,)), client=client, sink=sink)
    assert result.exchange.extracted.content == "{}"
    assert sink.records[-1].request.model == ""
    assert item.target.defaults.provider.settings.model == "configured-model"
