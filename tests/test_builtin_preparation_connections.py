"""Actual provider preparation against source-authored inputs, not patched adapter leaves."""

import json
from copy import deepcopy
from dataclasses import replace

import httpx
import pytest
from test_builtin_provider_connections import Kind, Mode, Sink, fixture
from test_builtin_provider_connections import initial as call_input
from test_llm_exchange_connections import Bytes

from backend_logic.llm.call.run import run as call
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    ClientRelativeEndpoint,
    Fresh,
    JsonObject,
    JsonSchema,
    Message,
    PreparationError,
    PreparedRequest,
    Recorded,
    RequestBody,
    SchemaEnvelopeDocument,
    SchemaName,
    Text,
)
from backend_logic.llm.request.prepare.run import run
from backend_logic.llm.structured.schema.contracts import SchemaDocument
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.target.contracts import ApiBase, EffectiveTarget, ModelName
from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.storage.files import JsonValue


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("mode", ["text", "object", "schema"])
@pytest.mark.parametrize("thinking", [False, True])
def test_real_preparation_matches_source_golden(kind: Kind, mode: Mode, thinking: bool) -> None:
    case = fixture(kind, mode, thinking)
    target = EffectiveTarget(case.provider.name, case.model, case.base, thinking)
    initial = Fresh(target, case.declared, case.response, TokenCount(32), "")
    before = deepcopy(initial)
    result = run(initial, adapter=case.provider)
    assert result.request.body == case.body
    assert result.request.effective_messages == case.effective
    assert result.request.output_tokens == case.output
    assert result.request.destination == AbsoluteEndpoint(str(case.base) + "/chat/completions")
    assert result.request.envelope == "json"
    assert result.response is case.response
    assert initial == before


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("thinking", [False, True])
async def test_actual_schema_request_crosses_mocktransport_without_finite_leaves(
    kind: Kind, thinking: bool
) -> None:
    case = fixture(kind, "schema", thinking)
    item, sink = call_input(case), Sink()
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert (
            request.content
            == json.dumps(case.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        assert request.url == str(case.base) + "/chat/completions"
        assert "cookie" not in request.headers and "x-owner" not in request.headers
        if kind == "deepseek":
            assert request.headers["authorization"] == "Bearer fixture-api-key"
        else:
            assert "authorization" not in request.headers
        return httpx.Response(200, stream=Bytes(json.dumps(case.envelope).encode()))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle),
        headers={"X-Owner": "not-for-generation"},
        cookies={"ambient": "owner-cookie"},
    ) as client:
        result = await call(
            item,
            registry=Registry((case.provider,)),
            client=client,
            sink=sink,
        )
        assert not client.is_closed and client.cookies.get("ambient") == "owner-cookie"
    assert len(requests) == result.recovery.attempt_count == 1
    assert result.exchange.extracted.content == case.content
    assert result.exchange.extracted.usage == case.usage
    assert sink.events[-1].request.body == case.body
    assert sink.events[-1].response is not None and sink.events[-1].response.admitted


def adapter_input(kind: Kind = "deepseek") -> AdapterInput:
    case = fixture(kind, "schema", False)
    return AdapterInput(
        EffectiveTarget(case.provider.name, case.model, case.base, False),
        (Message("user", "Olá"),),
        case.response,
        SchemaEnvelopeDocument({"name": "speech", "schema": case.schema}),
        TokenCount(32),
    )


@pytest.mark.parametrize("existing", [False, True])
def test_deepseek_exact_unicode_schema_first_system_without_caller_mutation(existing: bool) -> None:
    initial = adapter_input()
    if existing:
        initial = replace(
            initial,
            messages=(
                Message("system", "Context  \n"),
                Message("system", "Other"),
                *initial.messages,
            ),
        )
    before = deepcopy(initial)
    result = DeepSeek().prepare(initial)
    suffix = (
        "Return only one JSON object that conforms exactly to this JSON Schema. "
        "Do not add markdown or keys outside the schema:\n"
        '{"type":"object","properties":{"speech":{"type":"string","description":"ação"}},'
        '"required":["speech"],"additionalProperties":false}'
    )
    assert result.effective_messages[0] == Message(
        "system", "Context\n\n" + suffix if existing else suffix
    )
    assert (
        result.effective_messages[1:] == initial.messages[1:]
        if existing
        else result.effective_messages[1:] == initial.messages
    )
    assert initial == before
    assert result.body["response_format"] == {"type": "json_object"}
    assert "\\u00e7" not in result.effective_messages[0].content


def test_llama_schema_is_detached_without_strict_or_schema_prose() -> None:
    initial = adapter_input("llama_cpp")
    result = Llama().prepare(initial)
    before = deepcopy(result)
    assert result.effective_messages == initial.messages
    assert result.body["response_format"] == {
        "type": "json_schema",
        "json_schema": initial.schema_envelope,
    }
    assert initial.schema_envelope is not None
    definition = initial.schema_envelope["schema"]
    assert isinstance(definition, dict)
    definition["description"] = "caller edit after preparation"
    initial.schema_envelope["strict"] = True
    assert result == before
    assert "strict" not in json.dumps(result.body)


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("budget", [1, 8191, 8192, 24576])
@pytest.mark.parametrize("thinking", [False, True])
def test_only_deepseek_thinking_expands_output(kind: Kind, budget: int, thinking: bool) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    initial = adapter_input(kind)
    initial = replace(
        initial,
        target=replace(initial.target, thinking_enabled=thinking),
        response=Text(),
        schema_envelope=None,
        output_tokens=TokenCount(budget),
    )
    prepared = provider.prepare(initial)
    provider.verify(prepared, target=initial.target)
    expected = max(budget, 8192) if kind == "deepseek" and thinking else budget
    assert prepared.output_tokens == prepared.body["max_tokens"] == expected
    assert "response_format" not in prepared.body
    assert ("reasoning_effort" in prepared.body) is (kind == "deepseek" and thinking)


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize(
    "failure", ["provider", "zero", "negative", "bool", "missing_schema", "extra_schema"]
)
def test_adaptation_rejects_incoherent_input(kind: Kind, failure: str) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    initial = adapter_input(kind)
    if failure == "provider":
        initial = replace(initial, target=replace(initial.target, provider=ProviderId("wrong")))
    elif failure == "zero":
        initial = replace(initial, output_tokens=TokenCount(0))
    elif failure == "negative":
        initial = replace(initial, output_tokens=TokenCount(-1))
    elif failure == "bool":
        initial = replace(initial, output_tokens=TokenCount(True))
    elif failure == "missing_schema":
        initial = replace(initial, schema_envelope=None)
    else:
        initial = replace(initial, response=JsonObject())
    with pytest.raises(PreparationError) as error:
        provider.prepare(initial)
    assert error.value.code == (
        "provider_mismatch" if failure == "provider" else "preparation_failed"
    )


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
def test_recorded_opaque_body_and_message_fields_are_not_rebuilt(
    kind: Kind, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    initial = adapter_input(kind)
    prepared = provider.prepare(initial)
    body = deepcopy(prepared.body)
    body["opaque"] = {"nested": ["leave", "unchanged"]}
    body["reasoning_effort"] = "archived-not-low"
    messages = body["messages"]
    assert isinstance(messages, list) and isinstance(messages[0], dict)
    messages[0]["opaque_message"] = {"key": 3}
    prepared = replace(prepared, body=RequestBody(body))
    before = deepcopy(prepared)

    def forbidden(provider: DeepSeek | Llama, initial: AdapterInput) -> PreparedRequest:
        pytest.fail("Recorded verification must never adapt")

    monkeypatch.setattr(type(provider), "prepare", forbidden)
    result = run(Recorded(initial.target, prepared, initial.response), adapter=provider)
    assert result.request == before and prepared == before
    body["opaque"] = None
    messages[0]["content"] = "caller edit"
    assert result.request == before


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("model", "wrong-model"),
        ("model", None),
        ("stream", True),
        ("stream", 0),
        ("stream", None),
        ("max_tokens", True),
        ("max_tokens", 0),
        ("max_tokens", -1),
        ("max_tokens", 32.0),
        ("max_tokens", "32"),
        ("max_tokens", 99),
        ("messages", None),
        ("messages", []),
        ("messages", [{"role": "user", "content": "changed"}]),
        ("response_format", None),
        ("response_format", {"type": "unsupported"}),
    ],
)
def test_verification_rejects_wire_metadata_mismatch(
    kind: Kind, field: str, value: JsonValue
) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    initial = adapter_input(kind)
    prepared = provider.prepare(initial)
    prepared.body[field] = value
    before = deepcopy(prepared)
    with pytest.raises(PreparationError, match="^inconsistent_request$"):
        provider.verify(prepared, target=initial.target)
    assert prepared == before


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize(
    "change",
    [
        "target",
        "provider",
        "destination",
        "budget",
        "boolbudget",
        "messages",
        "envelope",
        "endpoint",
    ],
)
def test_verification_rejects_invalid_metadata(kind: Kind, change: str) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    initial = adapter_input(kind)
    prepared = provider.prepare(initial)
    target = initial.target
    if change == "target":
        target = replace(target, model=ModelName("different"))
    elif change == "provider":
        target = replace(target, provider=ProviderId("different"))
        prepared = replace(prepared, target=target)
    elif change == "destination":
        prepared = replace(prepared, destination=AbsoluteEndpoint("https://outside.invalid"))
    elif change == "budget":
        prepared = replace(prepared, output_tokens=TokenCount(33))
    elif change == "boolbudget":
        prepared = replace(prepared, output_tokens=TokenCount(True))
    elif change == "messages":
        prepared = replace(prepared, effective_messages=(Message("assistant", "different"),))
    elif change == "envelope":
        prepared = replace(prepared, envelope="sse")
    else:
        target = replace(target, api_base=ApiBase("https://outside.invalid"))
        prepared = replace(
            prepared,
            target=target,
            destination=AbsoluteEndpoint("https://outside.invalid/chat/completions"),
        )
    with pytest.raises(PreparationError, match="^inconsistent_request$"):
        provider.verify(prepared, target=target)


@pytest.mark.parametrize("thinking", [None, {}, {"type": "disabled"}, {"type": True}])
def test_deepseek_thinking_must_match_effective_override(thinking: JsonValue) -> None:
    initial = adapter_input()
    initial = replace(initial, target=replace(initial.target, thinking_enabled=True))
    prepared = DeepSeek().prepare(initial)
    prepared.body["thinking"] = thinking
    with pytest.raises(PreparationError):
        DeepSeek().verify(prepared, target=initial.target)


def test_recorded_deepseek_budget_override_does_not_apply_fresh_thinking_floor() -> None:
    initial = adapter_input()
    initial = replace(initial, target=replace(initial.target, thinking_enabled=True))
    prepared = DeepSeek().prepare(initial)
    assert prepared.output_tokens == 8192
    prepared.body["max_tokens"] = 32
    prepared = replace(prepared, output_tokens=TokenCount(32))
    before = deepcopy(prepared)
    result = run(Recorded(initial.target, prepared, initial.response), adapter=DeepSeek())
    assert result.request == before
    assert result.request.output_tokens == result.request.body["max_tokens"] == 32


@pytest.mark.parametrize("value", [1, None, "true"])
def test_llama_cache_flag_is_exact_boolean(value: JsonValue) -> None:
    initial = adapter_input("llama_cpp")
    prepared = Llama().prepare(initial)
    prepared.body["cache_prompt"] = value
    with pytest.raises(PreparationError):
        Llama().verify(prepared, target=initial.target)


@pytest.mark.parametrize("mode", ["absent", "true", "false"])
def test_recorded_llama_preserves_optional_cache_choice(mode: str) -> None:
    initial = adapter_input("llama_cpp")
    prepared = Llama().prepare(initial)
    assert prepared.body["cache_prompt"] is True
    if mode == "absent":
        del prepared.body["cache_prompt"]
    else:
        prepared.body["cache_prompt"] = mode == "true"
    before = deepcopy(prepared)
    result = run(Recorded(initial.target, prepared, initial.response), adapter=Llama())
    assert result.request == before


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("mode", ["text", "json_object"])
def test_recorded_format_keeps_opaque_fields(kind: Kind, mode: str) -> None:
    initial = adapter_input(kind)
    provider = DeepSeek() if kind == "deepseek" else Llama()
    prepared = provider.prepare(initial)
    prepared.body["response_format"] = {"type": mode, "extra": ["opaque"]}
    before = deepcopy(prepared)
    provider.verify(prepared, target=initial.target)
    assert prepared == before


@pytest.mark.parametrize("schema", [None, {}, {"name": "probe", "schema": []}])
def test_llama_recorded_native_schema_requires_object_definition(schema: JsonValue) -> None:
    initial = adapter_input("llama_cpp")
    prepared = Llama().prepare(initial)
    prepared.body["response_format"] = {"type": "json_schema", "json_schema": schema}
    with pytest.raises(PreparationError):
        Llama().verify(prepared, target=initial.target)


@pytest.mark.parametrize(
    "schema",
    [
        {"schema": {}},
        {"name": None, "schema": {}},
        {"name": 1, "schema": {}},
        {"strict": None, "schema": {}, "vendor": {"flag": False}},
    ],
)
def test_llama_recorded_native_metadata_is_not_restricted_to_named_core_schema(
    schema: dict[str, JsonValue],
) -> None:
    initial = adapter_input("llama_cpp")
    prepared = Llama().prepare(initial)
    prepared.body["response_format"] = {"type": "json_schema", "json_schema": schema}
    before = deepcopy(prepared)
    serialized_before = json.dumps(prepared.body, ensure_ascii=False)
    Llama().verify(prepared, target=initial.target)
    assert prepared == before
    assert json.dumps(prepared.body, ensure_ascii=False) == serialized_before


def test_deepseek_recorded_native_schema_is_not_its_wire_contract() -> None:
    initial = adapter_input()
    prepared = DeepSeek().prepare(initial)
    prepared.body["response_format"] = {
        "type": "json_schema",
        "json_schema": {"name": "probe", "schema": {}},
    }
    with pytest.raises(PreparationError):
        DeepSeek().verify(prepared, target=initial.target)


def test_llama_relative_endpoint_and_empty_model_are_preserved() -> None:
    initial = adapter_input("llama_cpp")
    initial = replace(
        initial, target=replace(initial.target, api_base=ApiBase(""), model=ModelName(""))
    )
    prepared = Llama().prepare(initial)
    Llama().verify(prepared, target=initial.target)
    assert prepared.destination == ClientRelativeEndpoint("/v1/chat/completions")
    assert prepared.body["model"] == ""


def test_schema_contract_remains_independent_of_deepseek_wire_fallback() -> None:
    document = SchemaDocument({"type": "object", "properties": {"speech": {"type": "string"}}})
    contract = JsonSchema(SchemaName("probe"), decode_schema(document))
    initial = adapter_input()
    result = run(
        Fresh(initial.target, initial.messages, contract, TokenCount(32), ""), adapter=DeepSeek()
    )
    assert result.response is contract
    assert result.request.body["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("field", ["role", "content"])
def test_equal_wire_and_metadata_do_not_admit_malformed_message(kind: Kind, field: str) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    initial = adapter_input(kind)
    prepared = provider.prepare(initial)
    message = prepared.effective_messages[0]
    messages = prepared.body["messages"]
    assert isinstance(messages, list) and isinstance(messages[0], dict)
    value: JsonValue = "tool" if field == "role" else 13
    # Explicit malformed callback output: type annotations do not perform runtime admission.
    object.__setattr__(message, field, value)
    messages[0][field] = value
    with pytest.raises(PreparationError, match="^inconsistent_request$"):
        provider.verify(prepared, target=initial.target)
