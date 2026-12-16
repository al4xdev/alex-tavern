"""Actual builtin/call/evidence connections for opaque source message forms, not remote features."""

import json
from copy import deepcopy
from dataclasses import replace
from typing import Literal

import httpx
import pytest
from test_source_counting_connections import Sink, source_input

from backend_logic.llm.call.contracts import CallError, Fresh, Input, Recorded
from backend_logic.llm.call.pipeline import Pipe as CallPipe
from backend_logic.llm.call.run import run as call
from backend_logic.llm.credentials.contracts import Credentials
from backend_logic.llm.estimate.run import run as estimate
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.request.contracts import (
    AdapterInput,
    ContentField,
    ExtensionField,
    PreparationError,
    RoleField,
    SchemaEnvelopeDocument,
    WireMessage,
)
from backend_logic.llm.request.messages.decode.run import run as decode
from backend_logic.llm.request.messages.encode.run import run as encode
from backend_logic.llm.target.contracts import TargetConfiguration
from backend_logic.llm.target.run import run as target
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.storage.files import JsonValue

type Kind = Literal["deepseek", "llama_cpp"]
type Mode = Literal["text", "object", "schema"]

INSTRUCTION = (
    "\n- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
    "use commas, periods, or parentheses instead."
)
SCHEMA_TAIL = (
    "\n\nReturn only one JSON object that conforms exactly to this JSON Schema. "
    'Do not add markdown or keys outside the schema:\n{"type":"object"}'
)


def builtin(kind: Kind) -> DeepSeek | Llama:
    return DeepSeek() if kind == "deepseek" else Llama()


def body_for(
    provider: DeepSeek | Llama, mode: Mode, messages: list[JsonValue]
) -> dict[str, JsonValue]:
    # Independent literal source oracle, not provider-generated expected data.
    body: dict[str, JsonValue] = {
        "model": "outside-catalog",
        "messages": deepcopy(messages),
        "max_tokens": 8192 if isinstance(provider, DeepSeek) else 32,
        "stream": False,
    }
    if isinstance(provider, Llama):
        body["cache_prompt"] = True
    if mode != "text":
        body["response_format"] = (
            {"type": "json_schema", "json_schema": {"name": "result", "schema": {"type": "object"}}}
            if isinstance(provider, Llama) and mode == "schema"
            else {"type": "json_object"}
        )
    if isinstance(provider, DeepSeek):
        body["thinking"] = {"type": "enabled"}
        body["reasoning_effort"] = "low"
    return body


async def execute(
    provider: DeepSeek | Llama,
    mode: Mode,
    incoming: list[JsonValue],
    expected: list[JsonValue],
    *,
    sanitized: list[JsonValue] | None = None,
) -> Sink:
    initial, _ = source_input(provider, mode)
    assert isinstance(initial.request, Fresh)
    messages = decode(incoming)
    initial = replace(initial, request=replace(initial.request, messages=messages))
    before, input_before = deepcopy(initial), deepcopy(incoming)
    expected_body = body_for(provider, mode, expected)
    sink = Sink()
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        assert (
            request.content
            == json.dumps(expected_body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        assert [record.phase for record in sink.records] == ["pre_credentials", "pre_dispatch"]
        payload: JsonValue = {
            "choices": [{"message": {"content": "plain" if mode == "text" else "{}"}}]
        }
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await call(initial, registry=Registry((provider,)), client=client, sink=sink)
    assert result.recovery.attempt_count == len(sent) == 1
    assert initial == before and incoming == input_before
    characters = 0
    for document in expected:
        assert isinstance(document, dict)
        characters += len(str(document.get("content", "")))
    private_expected = expected if sanitized is None else sanitized
    for record in sink.records:
        assert list(encode(record.request.effective_messages)) == private_expected
        assert record.request.body == body_for(provider, mode, private_expected)
        assert record.input_estimate.characters == characters
        assert record.input_estimate.tokens == characters // 4
    return sink


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("mode", ["text", "object", "schema"])
@pytest.mark.parametrize("content", [None, [True, None], {"flag": True, "value": None}])
async def test_first_system_missing_content_appends_key_and_keeps_every_other_field(
    kind: Kind,
    mode: Mode,
    content: JsonValue,
) -> None:
    incoming: list[JsonValue] = [
        {"name": "first", "role": "system", "cache_control": {"kind": "opaque"}},
        {"content": content, "role": "vendor-step", "name": "opaque-user"},
        {"role": "system", "content": "Later system unchanged", "extra": [1, False]},
        {"role": "developer", "content": "Developer unchanged"},
    ]
    expected = deepcopy(incoming)
    first = expected[0]
    assert isinstance(first, dict)
    first["content"] = INSTRUCTION + (
        SCHEMA_TAIL if kind == "deepseek" and mode == "schema" else ""
    )
    sink = await execute(builtin(kind), mode, incoming, expected)
    encoded = encode(sink.records[-1].request.effective_messages)
    assert tuple(encoded[0]) == ("name", "role", "cache_control", "content")
    assert tuple(encoded[1]) == ("content", "role", "name")
    original_first = incoming[0]
    assert isinstance(original_first, dict) and "content" not in original_first


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("mode", ["text", "schema"])
@pytest.mark.parametrize("container", ["list", "object"])
async def test_instruction_membership_bypasses_rstrip_without_stringifying_wire(
    kind: Kind,
    mode: Mode,
    container: Literal["list", "object"],
) -> None:
    content: JsonValue = [INSTRUCTION] if container == "list" else {INSTRUCTION: True}
    incoming: list[JsonValue] = [{"content": content, "role": "system", "name": "keep-order"}]
    expected = deepcopy(incoming)
    first = expected[0]
    assert isinstance(first, dict)
    if kind == "deepseek" and mode == "schema":
        first["content"] = str(content) + SCHEMA_TAIL
    sink = await execute(builtin(kind), mode, incoming, expected)
    assert tuple(encode(sink.records[-1].request.effective_messages)[0]) == (
        "content",
        "role",
        "name",
    )


async def assert_before_effects(
    provider: DeepSeek | Llama,
    initial: Input,
    monkeypatch: pytest.MonkeyPatch,
    *,
    code: Literal["preparation_failed", "inconsistent_request"],
) -> None:
    effects: list[str] = []
    sink = Sink()

    async def forbidden_resolve(
        self: DeepSeek | Llama,
        initial: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        effects.append("authorization")
        raise AssertionError("Invalid preparation must not enter credentials")

    def forbidden_dispatch(request: httpx.Request) -> httpx.Response:
        effects.append("dispatch")
        raise AssertionError("Invalid preparation must not dispatch")

    monkeypatch.setattr(type(provider), "resolve", forbidden_resolve)
    registry = Registry((provider,))
    # The pure segment retains the precise failure; the call root exposes a safe receipt.
    with pytest.raises(PreparationError) as prepared:
        CallPipe.get(initial).prepare(registry=registry)
    assert prepared.value.code == code
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden_dispatch)) as client:
        with pytest.raises(CallError) as caught:
            await call(initial, registry=registry, client=client, sink=sink)
    recovery = caught.value.recovery
    assert recovery.scope == "prepare" and recovery.attempt_count == 0
    assert recovery.authorizations == () and recovery.attempts == ()
    assert recovery.result is None
    assert recovery.pending_evidence is None and recovery.pending_evidence_phase is None
    assert effects == [] and sink.records == []


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize(
    "content", [None, True, 1, 2.5, [], {}, ["not the instruction"], {"other": INSTRUCTION}]
)
async def test_invalid_system_policy_stops_before_authorization_evidence_or_transport(
    kind: Kind,
    content: JsonValue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = builtin(kind)
    initial, _ = source_input(provider, "schema")
    assert isinstance(initial.request, Fresh)
    messages = (WireMessage((RoleField("system"), ContentField(content))),)
    initial = replace(initial, request=replace(initial.request, messages=messages))
    await assert_before_effects(provider, initial, monkeypatch, code="preparation_failed")


@pytest.mark.parametrize("content", [None, [True, None], {"first": True, "second": None}])
def test_direct_deepseek_schema_adaptation_stringifies_where_shared_policy_would_not(
    content: JsonValue,
) -> None:
    provider = DeepSeek()
    initial, _ = source_input(provider, "schema")
    assert isinstance(initial.request, Fresh)
    configured = target(initial.target, policy=provider)
    incoming: list[JsonValue] = [{"content": content, "role": "system", "extra": "preserve"}]
    before = deepcopy(incoming)
    prepared = provider.prepare(
        AdapterInput(
            configured.target,
            decode(incoming),
            initial.request.response,
            SchemaEnvelopeDocument({"name": "result", "schema": {"type": "object"}}),
            TokenCount(32),
        )
    )
    provider.verify(prepared, target=configured.target)
    assert prepared.body["messages"] == [
        {"content": str(content) + SCHEMA_TAIL, "role": "system", "extra": "preserve"}
    ]
    assert tuple(encode(prepared.effective_messages)[0]) == ("content", "role", "extra")
    assert incoming == before


def test_estimate_is_python_repr_with_distinct_missing_and_null_without_wire_coercion() -> None:
    source: list[JsonValue] = [
        {"role": "assistant"},
        {"role": "tool", "content": None},
        {"content": [True, None], "role": "vendor"},
    ]
    messages = decode(source)
    result = estimate(messages)
    assert result.characters == 16 and result.tokens == 4  # 0 + len('None')4 + repr12.
    content: JsonValue = [True, None]
    assert len(str(content)) == 12
    assert len(json.dumps(content)) == 12  # Default JSON whitespace is not the wire policy.
    assert len(json.dumps(content, separators=(",", ":"))) == 11
    assert list(encode(messages)) == source


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
async def test_evidence_masks_nested_secrets_even_in_opaque_role_and_extension_fields(
    kind: Kind,
) -> None:
    incoming: list[JsonValue] = [
        {
            "role": {"authorization": "role-private"},
            "content": {"token": "content-private", "visible": [True, None]},
            "extra": {"api_key": "extension-private", "visible": "keep"},
        }
    ]
    expected: list[JsonValue] = [
        {"role": "system", "content": INSTRUCTION.strip()},
        *deepcopy(incoming),
    ]
    sanitized: list[JsonValue] = [
        {"role": "system", "content": INSTRUCTION.strip()},
        {
            "role": {"authorization": "[REDACTED]"},
            "content": {"token": "[REDACTED]", "visible": [True, None]},
            "extra": {"api_key": "[REDACTED]", "visible": "keep"},
        },
    ]
    sink = await execute(builtin(kind), "text", incoming, expected, sanitized=sanitized)
    for record in sink.records:
        assert record.submitted_messages is not None
        assert list(encode(record.submitted_messages)) == sanitized[1:]
        submitted: list[JsonValue] = list(encode(record.submitted_messages))
        saved = json.dumps(record.request.body) + json.dumps(submitted)
        assert all(
            secret not in saved
            for secret in ("role-private", "content-private", "extension-private")
        )


async def test_resolver_secret_is_redacted_in_wire_role_content_and_extension_name() -> None:
    incoming: list[JsonValue] = [
        {
            "role": "fixture-key",
            "content": ["literal fixture-key"],
            "fixture-key": {"visible": "fixture-key"},
        }
    ]
    expected: list[JsonValue] = [
        {"role": "system", "content": INSTRUCTION.strip()},
        *deepcopy(incoming),
    ]
    sanitized: list[JsonValue] = [
        {"role": "system", "content": INSTRUCTION.strip()},
        {
            "role": "[REDACTED]",
            "content": ["literal [REDACTED]"],
            "[REDACTED]": {"visible": "[REDACTED]"},
        },
    ]
    sink = await execute(DeepSeek(), "text", incoming, expected, sanitized=sanitized)
    for record in sink.records:
        assert "fixture-key" not in json.dumps(record.request.body)
        assert record.submitted_messages is not None
        assert list(encode(record.submitted_messages)) == sanitized[1:]


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
def test_preparation_detaches_per_message_values_from_input_and_from_wire_body(kind: Kind) -> None:
    provider = builtin(kind)
    initial, _ = source_input(provider, "text")
    assert isinstance(initial.request, Fresh)
    configured = target(initial.target, policy=provider)
    shared: list[JsonValue] = [True, None]
    messages = (
        WireMessage((RoleField("user"), ContentField(shared))),
        WireMessage((RoleField("vendor"), ContentField(shared))),
    )
    prepared = provider.prepare(
        AdapterInput(
            configured.target,
            messages,
            initial.request.response,
            None,
            TokenCount(32),
        )
    )
    provider.verify(prepared, target=configured.target)
    shared.append("caller mutation")
    wire = prepared.body["messages"]
    assert isinstance(wire, list)
    first, second = wire
    assert isinstance(first, dict) and isinstance(second, dict)
    left, right = first["content"], second["content"]
    assert isinstance(left, list) and isinstance(right, list)
    assert left == right == [True, None] and left is not right
    left.append("wire mutation")
    assert right == [True, None]
    assert encode(prepared.effective_messages)[0]["content"] == [True, None]
    assert shared == [True, None, "caller mutation"]


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize(
    "fault",
    [
        "role",
        "missing_role",
        "missing_content",
        "null_vs_absent",
        "bool_int",
        "int_float",
        "extension_bool_int",
        "nested_bool_int",
        "nested_int_float",
    ],
)
async def test_recorded_mismatches_fail_before_effects_without_weakening_archive_coherence(
    kind: Kind,
    fault: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = builtin(kind)
    initial, _ = source_input(provider, "text")
    assert isinstance(initial.request, Fresh)
    configured = target(initial.target, policy=provider)
    messages = (WireMessage((RoleField("vendor"), ContentField(1), ExtensionField("flag", True))),)
    prepared = provider.prepare(
        AdapterInput(
            configured.target,
            messages,
            initial.request.response,
            None,
            TokenCount(32),
        )
    )
    wire = prepared.body["messages"]
    assert isinstance(wire, list) and isinstance(wire[0], dict)
    first = wire[0]
    if fault == "role":
        first["role"] = "different-vendor"
    elif fault == "missing_role":
        del first["role"]
    elif fault == "missing_content":
        del first["content"]
    elif fault == "null_vs_absent":
        first["content"] = None
        prepared = replace(
            prepared,
            effective_messages=(WireMessage((RoleField("vendor"), ExtensionField("flag", True))),),
        )
    elif fault == "bool_int":
        first["content"] = True
    elif fault == "int_float":
        first["content"] = 1.0
    elif fault in ("nested_bool_int", "nested_int_float"):
        first["content"] = {"nested": [True if fault == "nested_bool_int" else 1.0]}
        prepared = replace(
            prepared,
            effective_messages=(
                WireMessage(
                    (
                        RoleField("vendor"),
                        ContentField({"nested": [1]}),
                        ExtensionField("flag", True),
                    )
                ),
            ),
        )
    else:
        assert fault == "extension_bool_int"
        first["flag"] = 1
    recorded = replace(initial, request=Recorded(prepared, initial.request.response))
    await assert_before_effects(provider, recorded, monkeypatch, code="inconsistent_request")


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
async def test_recorded_wire_only_extras_survive_without_fresh_instruction_or_reconstruction(
    kind: Kind,
) -> None:
    provider = builtin(kind)
    initial, _ = source_input(provider, "text")
    assert isinstance(initial.request, Fresh)
    configured = target(initial.target, policy=provider)
    messages = (WireMessage((RoleField("vendor"), ContentField(None))),)
    prepared = provider.prepare(
        AdapterInput(
            configured.target,
            messages,
            initial.request.response,
            None,
            TokenCount(32),
        )
    )
    wire = prepared.body["messages"]
    assert isinstance(wire, list) and isinstance(wire[0], dict)
    wire[0]["unrepresented"] = {"opaque": [True, None]}
    prepared.body["production_only"] = "retained"
    expected = deepcopy(prepared.body)
    initial = replace(initial, request=Recorded(prepared, initial.request.response))
    sink = Sink()
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert (
            request.content
            == json.dumps(expected, ensure_ascii=False, separators=(",", ":")).encode()
        )
        response: JsonValue = {"choices": [{"message": {"content": "plain"}}]}
        return httpx.Response(200, json=response)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await call(initial, registry=Registry((provider,)), client=client, sink=sink)
    assert result.recovery.attempt_count == len(requests) == 1
    assert prepared.body == expected
    for record in sink.records:
        assert record.submitted_messages is None
        assert record.request.effective_messages == messages
        assert record.request.body == expected
        assert record.input_estimate.characters == 4 and record.input_estimate.tokens == 1
