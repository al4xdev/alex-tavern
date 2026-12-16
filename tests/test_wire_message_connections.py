"""Coordinator source-derived wire-message rehearsals through the actual call owner."""

import json
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Literal

import httpx
import pytest
from test_llm_exchange_connections import Bytes
from test_source_counting_connections import Sink, source_input

from backend_logic.llm.call.contracts import Fresh, Recorded
from backend_logic.llm.call.run import run as call
from backend_logic.llm.estimate.contracts import CharacterCount, EstimatedTokens, PromptEstimate
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.request.contracts import (
    ContentField,
    ExtensionField,
    MessageDocument,
    PromptMessage,
    RoleField,
    WireMessage,
)
from backend_logic.llm.request.contracts import Fresh as RequestFresh
from backend_logic.llm.request.messages.decode.pipeline import Pipe as DecodePipe
from backend_logic.llm.request.messages.decode.run import run as decode
from backend_logic.llm.request.messages.encode.pipeline import Pipe as EncodePipe
from backend_logic.llm.request.messages.encode.run import run as encode
from backend_logic.llm.request.messages.policy.pipeline import Pipe as PolicyPipe
from backend_logic.llm.request.messages.verify.pipeline import Pipe as VerifyPipe
from backend_logic.llm.request.prepare.run import run as prepare
from backend_logic.llm.target.run import run as target
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.storage.files import JsonValue

type Mode = Literal["text", "object", "schema"]


@dataclass(frozen=True)
class Binding:
    messages: tuple[PromptMessage, ...]
    documents: tuple[MessageDocument, ...]


def boundary(system: str, *, redacted: bool = False) -> Binding:
    secret = "[REDACTED]" if redacted else "fixture-key"
    messages: tuple[PromptMessage, ...] = (
        WireMessage(
            (
                ExtensionField("name", "context"),
                RoleField("system"),
                ContentField(system),
                ExtensionField("api_key", secret),
            )
        ),
        WireMessage(
            (
                ContentField([True, None]),
                RoleField("vendor-step"),
                ExtensionField("model", "metadata-only"),
            )
        ),
        WireMessage((RoleField("tool"), ContentField(None))),
        WireMessage((RoleField("assistant"), ExtensionField("name", "missing-content"))),
    )
    # Independent source-authored wire objects, including noncanonical key order.
    documents = (
        MessageDocument(
            {"name": "context", "role": "system", "content": system, "api_key": secret}
        ),
        MessageDocument({"content": [True, None], "role": "vendor-step", "model": "metadata-only"}),
        MessageDocument({"role": "tool", "content": None}),
        MessageDocument({"role": "assistant", "name": "missing-content"}),
    )
    return Binding(messages, documents)


def document_list(binding: Binding) -> list[JsonValue]:
    return [deepcopy(document) for document in binding.documents]


def finite_codecs(monkeypatch: pytest.MonkeyPatch, bindings: tuple[Binding, ...]) -> None:
    def serialize(pipe: EncodePipe) -> EncodePipe:
        for binding in bindings:
            if pipe.container.input == binding.messages:
                pipe.container.documents = tuple(deepcopy(item) for item in binding.documents)
                return pipe
        raise AssertionError("Unexpected typed-message handoff in finite encoding")

    def admit(pipe: DecodePipe) -> DecodePipe:
        assert pipe.container.received
        for binding in bindings:
            if pipe.container.input == document_list(binding):
                pipe.container.documents = tuple(deepcopy(item) for item in binding.documents)
                return pipe
        raise AssertionError("Unexpected external-message handoff in finite admission")

    def classify(pipe: DecodePipe) -> DecodePipe:
        for binding in bindings:
            if pipe.container.documents == binding.documents:
                pipe.container.messages = deepcopy(binding.messages)
                return pipe
        raise AssertionError("Unexpected message documents in finite classification")

    monkeypatch.setattr(EncodePipe, "serialize", serialize)
    monkeypatch.setattr(DecodePipe, "admit_documents", admit)
    monkeypatch.setattr(DecodePipe, "classify", classify)


def finite_policy(
    monkeypatch: pytest.MonkeyPatch, original: Binding, instructed: Binding, instruction: str
) -> None:
    def instruct(pipe: PolicyPipe) -> PolicyPipe:
        item = pipe.container.input
        assert item is not None and item.instruction == instruction
        assert item.messages == original.messages
        assert pipe.container.documents == list(original.documents)
        pipe.container.documents = list(deepcopy(instructed.documents))
        pipe.container.applied = True
        return pipe

    monkeypatch.setattr(PolicyPipe, "instruct", instruct)


def finite_verify(monkeypatch: pytest.MonkeyPatch, effective: Binding) -> None:
    def check(pipe: VerifyPipe) -> VerifyPipe:
        item = pipe.container.input
        assert item is not None and item.messages == effective.messages
        assert item.wire == document_list(effective)
        assert pipe.container.declared == effective.documents
        pipe.container.checked = True
        return pipe

    monkeypatch.setattr(VerifyPipe, "check", check)


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("mode", ["text", "object", "schema"])
@pytest.mark.parametrize("finite", [True, False])
async def test_wire_fields_cross_policy_provider_estimate_and_private_evidence(
    monkeypatch: pytest.MonkeyPatch,
    kind: Literal["deepseek", "llama_cpp"],
    mode: Mode,
    finite: bool,
) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    initial, _ = source_input(provider, mode)
    assert isinstance(initial.request, Fresh)
    instruction = (
        "\n- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
        "use commas, periods, or parentheses instead."
    )
    original, instructed = boundary("Context"), boundary("Context" + instruction)
    effective_system = "Context" + instruction
    if kind == "deepseek" and mode == "schema":
        effective_system += (
            "\n\nReturn only one JSON object that conforms exactly to this JSON Schema. "
            'Do not add markdown or keys outside the schema:\n{"type":"object"}'
        )
    effective = boundary(effective_system)
    private_submitted, private_effective = (
        boundary("Context", redacted=True),
        boundary(effective_system, redacted=True),
    )
    if finite:
        finite_codecs(
            monkeypatch, (original, instructed, effective, private_submitted, private_effective)
        )
        finite_policy(monkeypatch, original, instructed, instruction)
        finite_verify(monkeypatch, effective)
    incoming = document_list(original)
    messages = decode(incoming)
    assert messages == original.messages
    initial = replace(initial, request=replace(initial.request, messages=messages))
    before = deepcopy(initial)
    sink = Sink()
    requests: list[httpx.Request] = []
    expected_body: dict[str, JsonValue] = {
        "model": "outside-catalog",
        "messages": document_list(effective),
        "max_tokens": 8192 if kind == "deepseek" else 32,
        "stream": False,
    }
    if kind == "llama_cpp":
        expected_body["cache_prompt"] = True
    if mode != "text":
        expected_body["response_format"] = (
            {"type": "json_schema", "json_schema": {"name": "result", "schema": {"type": "object"}}}
            if kind == "llama_cpp" and mode == "schema"
            else {"type": "json_object"}
        )
    if kind == "deepseek":
        expected_body["thinking"] = {"type": "enabled"}
        expected_body["reasoning_effort"] = "low"
    expected_bytes = json.dumps(expected_body, ensure_ascii=False, separators=(",", ":")).encode()

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.content == expected_bytes
        assert [record.phase for record in sink.records] == ["pre_credentials", "pre_dispatch"]
        result: dict[str, JsonValue] = {
            "choices": [{"message": {"content": "raw" if mode == "text" else "{}"}}]
        }
        return httpx.Response(200, stream=Bytes(json.dumps(result).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await call(initial, registry=Registry((provider,)), client=client, sink=sink)
    assert result.recovery.attempt_count == len(requests) == 1
    assert initial == before and incoming == document_list(original)
    record = sink.records[-1]
    assert record.submitted_messages == private_submitted.messages
    assert record.request.effective_messages == private_effective.messages
    # [True, None] is Python repr12, None is4, absent content0; not JSON length or extras.
    chars = CharacterCount(len(effective_system) + 12 + 4)
    assert record.input_estimate == PromptEstimate(chars, EstimatedTokens(chars // 4))
    assert record.request.body["messages"] == document_list(private_effective)
    assert "fixture-key" not in json.dumps(document_list(private_effective))
    encoded = encode(record.request.effective_messages)
    assert tuple(encoded[0]) == ("name", "role", "content", "api_key")
    assert tuple(encoded[1]) == ("content", "role", "model")
    assert "content" not in encoded[3] and encoded[2]["content"] is None


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
async def test_recorded_wire_message_does_not_receive_fresh_policy_again(
    monkeypatch: pytest.MonkeyPatch, kind: Literal["deepseek", "llama_cpp"]
) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    initial, _ = source_input(provider, "object")
    assert isinstance(initial.request, Fresh)
    configured = target(initial.target, policy=provider)
    original = boundary("Context")
    prepared = prepare(
        RequestFresh(
            configured.target,
            original.messages,
            initial.request.response,
            initial.request.output_tokens,
            "",
        ),
        adapter=provider,
    )
    recorded = replace(initial, request=Recorded(prepared.request, initial.request.response))
    before = deepcopy(prepared.request.body)

    def forbidden_policy(pipe: PolicyPipe) -> PolicyPipe:
        raise AssertionError("Recorded must not add Fresh policy")

    monkeypatch.setattr(PolicyPipe, "instruct", forbidden_policy)
    sink = Sink()

    def handle(request: httpx.Request) -> httpx.Response:
        assert (
            request.content
            == json.dumps(before, ensure_ascii=False, separators=(",", ":")).encode()
        )
        body: dict[str, JsonValue] = {"choices": [{"message": {"content": "{}"}}]}
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        await call(recorded, registry=Registry((provider,)), client=client, sink=sink)
    assert sink.records[-1].submitted_messages is None and prepared.request.body == before
