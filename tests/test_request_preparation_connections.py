"""Actual preparation/schema runs; pure fake adapters, never network or credentials."""

import json
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Literal, Self

import pytest
from test_schema_definition_connections import SimulatedDecode, SimulatedEncode
from test_schema_definition_connections import prepare as prepare_schema

from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    BoundRequest,
    ClientRelativeEndpoint,
    Fresh,
    Input,
    JsonObject,
    JsonSchema,
    JsonSchemaEnvelope,
    Message,
    Output,
    PreparationError,
    PreparedRequest,
    PromptMessage,
    Recorded,
    RequestBody,
    ResponseContract,
    SchemaName,
    Text,
)
from backend_logic.llm.request.prepare.container import Container
from backend_logic.llm.request.prepare.pipeline import Pipe
from backend_logic.llm.request.prepare.run import run
from backend_logic.llm.structured.schema.contracts import AdmittedSchema
from backend_logic.llm.structured.schema.decode.pipeline import Pipe as Decode
from backend_logic.llm.structured.schema.decode.run import run as decode
from backend_logic.llm.structured.schema.encode.pipeline import Pipe as Encode
from backend_logic.llm.target.contracts import ApiBase, EffectiveTarget, ModelName
from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.storage.files import JsonValue

type Case = Literal[
    "native_schema",
    "fallback_schema",
    "json_object",
    "text",
    "stream",
    "no_system",
    "empty_messages",
    "already_instructed",
    "replay",
    "relative",
    "provider_mismatch",
    "prepare_error",
    "target_mismatch",
    "body_mismatch",
    "verify_error",
    "result_error",
]


def text_messages(messages: tuple[PromptMessage, ...]) -> tuple[Message, ...]:
    """These finite adapters deliberately accept only their source-authored text fixtures."""
    result: list[Message] = []
    for message in messages:
        assert isinstance(message, Message)
        result.append(message)
    return tuple(result)


@dataclass
class Simulation(Container):
    fail_result: bool = False
    instruction_calls: int = 0


class SimulatedPrepare(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    def instruct(self, *, punctuation_instruction: str) -> Self:
        initial = self.container.input
        assert isinstance(initial, Fresh) and initial.output_tokens > 0
        self.container.instruction_calls += 1
        assert "U+2014" in punctuation_instruction and "U+2013" in punctuation_instruction
        block = f"\n- Always respond and write in {initial.language}." if initial.language else ""
        block += "\n- " + punctuation_instruction
        messages = list(text_messages(initial.messages))
        for index, message in enumerate(messages):
            if message.role == "system":
                if block not in message.content:
                    messages[index] = Message("system", message.content.rstrip() + block)
                break
        else:
            messages.insert(0, Message("system", block.strip()))
        self.container.messages = tuple(messages)
        return self

    def take_recorded(self) -> Self:
        assert isinstance(self.container.input, Recorded)
        self.container.candidate = self.container.input.request
        return self

    def detach_candidate(self) -> Self:
        assert self.container.candidate is not None and self.container.candidate.output_tokens > 0
        self.container.prepared = deepcopy(self.container.candidate)
        return self

    def materialize(self) -> Output:
        assert self.container.verified is True
        assert self.container.prepared is not None and self.container.input is not None
        if self.container.fail_result:
            raise RuntimeError("synthetic preparation result failure")
        return Output(BoundRequest(self.container.prepared), self.container.input.response)


@dataclass
class FakeAdapter:
    name: ProviderId
    case: Case
    preparations: list[AdapterInput] = field(default_factory=list)
    verifications: list[PreparedRequest] = field(default_factory=list)
    returned: PreparedRequest | None = None

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        self.preparations.append(initial)
        if self.case == "prepare_error":
            raise ValueError("synthetic private preparation detail")
        messages = text_messages(initial.messages)
        tokens = initial.output_tokens
        body: dict[str, JsonValue] = {"model": initial.target.model}
        if isinstance(initial.response, (JsonSchema, JsonSchemaEnvelope)):
            assert initial.schema_envelope is not None
            if self.case == "fallback_schema":
                # Synthetic capability fallback, not an implementation of DeepSeek.
                messages = (
                    Message(
                        "system",
                        messages[0].content
                        + "\nSchema: "
                        + json.dumps(initial.schema_envelope["schema"]),
                    ),
                    *messages[1:],
                )
                tokens = TokenCount(max(tokens, 8192))
                body["response_format"] = {"type": "json_object"}
            else:
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": initial.schema_envelope,
                }
        elif isinstance(initial.response, JsonObject):
            assert initial.schema_envelope is None
            body["response_format"] = {"type": "json_object"}
        else:
            assert initial.schema_envelope is None
        body["messages"] = [
            {"role": message.role, "content": message.content} for message in messages
        ]
        body["max_tokens"] = tokens
        body["stream"] = self.case == "stream"
        destination: AbsoluteEndpoint | ClientRelativeEndpoint = (
            ClientRelativeEndpoint("/v1/chat/completions")
            if not initial.target.api_base
            else AbsoluteEndpoint(initial.target.api_base.rstrip("/") + "/chat/completions")
        )
        target = initial.target
        if self.case == "target_mismatch":
            target = replace(target, model=ModelName("stale-model"))
        if self.case == "body_mismatch":
            body["model"] = "different-wire-model"
        self.returned = PreparedRequest(
            target,
            destination,
            RequestBody(body),
            messages,
            tokens,
            "sse" if self.case == "stream" else "json",
        )
        return self.returned

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        self.verifications.append(prepared)
        if self.case == "verify_error":
            raise ValueError("synthetic private verification detail")
        if prepared.body["model"] != target.model:
            raise ValueError("body target mismatch")
        assert prepared.body["max_tokens"] == prepared.output_tokens
        assert prepared.body["stream"] is (prepared.envelope == "sse")
        assert prepared.body["messages"] == [
            {"role": message.role, "content": message.content}
            for message in text_messages(prepared.effective_messages)
        ]
        if target.api_base:
            assert prepared.destination == AbsoluteEndpoint(
                target.api_base.rstrip("/") + "/chat/completions"
            )
        else:
            assert prepared.destination == ClientRelativeEndpoint("/v1/chat/completions")


@pytest.mark.parametrize(
    "case",
    [
        "native_schema",
        "fallback_schema",
        "json_object",
        "text",
        "stream",
        "no_system",
        "empty_messages",
        "already_instructed",
        "replay",
        "relative",
        "provider_mismatch",
        "prepare_error",
        "target_mismatch",
        "body_mismatch",
        "verify_error",
        "result_error",
    ],
)
def test_request_preparation_preserves_semantics_and_skips_replay_readaptation(
    case: Case,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema_frame, frames = prepare_schema("nested")
    encoders: list[SimulatedEncode] = []

    def decode_factory(initial: JsonValue) -> Decode:
        pipe = SimulatedDecode()
        pipe.container.input, pipe.container.frames = initial, frames
        return pipe

    def encode_factory(initial: AdmittedSchema) -> Encode:
        pipe = SimulatedEncode()
        pipe.container.input, pipe.container.frames = initial, frames
        encoders.append(pipe)
        return pipe

    monkeypatch.setattr(Decode, "get", staticmethod(decode_factory))
    monkeypatch.setattr(Encode, "get", staticmethod(encode_factory))
    schema = decode(schema_frame.document)
    response: ResponseContract = JsonSchema(SchemaName("scene_note"), schema)
    if case in {"text", "stream", "no_system", "empty_messages", "already_instructed", "relative"}:
        response = Text()
    elif case == "json_object":
        response = JsonObject()
    target = EffectiveTarget(
        ProviderId("fixture"),
        ModelName("effective-model"),
        ApiBase("" if case == "relative" else "https://fixture.example/v1"),
        case == "fallback_schema",
    )
    language = "Português" if case in {"native_schema", "already_instructed"} else ""
    system = "Cena pública."
    if case == "already_instructed":
        system += (
            "\n- Always respond and write in Português.\n- Do not use Unicode em dash (U+2014) "
            "or en dash (U+2013) anywhere in your writing; "
            "use commas, periods, or parentheses instead."
        )
    messages: tuple[Message, ...] = (Message("system", system), Message("user", "A porta se abre."))
    if case == "no_system":
        messages = (messages[1],)
    elif case == "empty_messages":
        messages = ()
    initial: Input = Fresh(target, messages, response, TokenCount(512), language)
    if case == "replay":
        recorded_messages = (
            Message("developer", "Already adapted policy and schema."),
            Message("user", "Archived input"),
        )
        recorded_body: dict[str, JsonValue] = {
            "model": target.model,
            "messages": [
                {"role": message.role, "content": message.content} for message in recorded_messages
            ],
            "max_tokens": 1024,
            "stream": False,
            "opaque_wire_field": {"keep": [0, False, None]},
        }
        initial = Recorded(
            target,
            PreparedRequest(
                target,
                AbsoluteEndpoint(target.api_base + "/chat/completions"),
                RequestBody(recorded_body),
                recorded_messages,
                TokenCount(1024),
                "json",
            ),
            response,
        )
    original = deepcopy(initial)
    adapter = FakeAdapter(
        ProviderId("wrong") if case == "provider_mismatch" else target.provider, case
    )
    parent = SimulatedPrepare()
    parent.container.fail_result = case == "result_error"

    def factory(value: Input) -> Pipe:
        parent.container.input = value
        return parent

    monkeypatch.setattr(Pipe, "get", staticmethod(factory))
    if case in {
        "provider_mismatch",
        "prepare_error",
        "target_mismatch",
        "body_mismatch",
        "verify_error",
    }:
        with pytest.raises(PreparationError) as failure:
            run(initial, adapter=adapter)
        expected: dict[str, str] = {
            "provider_mismatch": "provider_mismatch",
            "prepare_error": "preparation_failed",
        }
        assert failure.value.code == expected.get(case, "inconsistent_request")
        assert "private" not in str(failure.value)
        assert parent.container.verified is None
        if case == "provider_mismatch":
            assert (
                not adapter.preparations and not encoders and not parent.container.instruction_calls
            )
        if case in {"provider_mismatch", "prepare_error", "target_mismatch"}:
            assert not adapter.verifications
    elif case == "result_error":
        with pytest.raises(RuntimeError, match="preparation result failure"):
            run(initial, adapter=adapter)
        assert parent.container.verified is True
        assert len(adapter.preparations) == len(adapter.verifications) == 1
    else:
        output = run(initial, adapter=adapter)
        assert output.response is response
        assert output.request.target == target
        assert parent.container.verified is True and len(adapter.verifications) == 1
        if case == "replay":
            assert isinstance(initial, Recorded)
            assert (
                not adapter.preparations and not encoders and not parent.container.instruction_calls
            )
            assert output.request == initial.request and output.request is not initial.request
            assert output.request.body is not initial.request.body
        else:
            assert isinstance(initial, Fresh)
            assert len(adapter.preparations) == 1 and parent.container.instruction_calls == 1
            assert adapter.preparations[0].response is response
            assert adapter.preparations[0].target is target
            first = output.request.effective_messages[0]
            assert isinstance(first, Message)
            assert first.content.count("U+2014") == 1
            if messages:
                assert output.request.effective_messages[-1] == messages[-1]
            else:
                assert len(output.request.effective_messages) == 1
                assert first.role == "system"
            assert ("Always respond" in first.content) is bool(language)
            if isinstance(response, JsonSchema):
                assert len(encoders) == 5
                assert adapter.preparations[0].schema_envelope == {
                    "name": "scene_note",
                    "schema": schema_frame.document,
                }
            else:
                assert not encoders
            if case == "fallback_schema":
                assert isinstance(output.response, JsonSchema)
                assert output.request.body["response_format"] == {"type": "json_object"}
                assert output.request.output_tokens == 8192
                assert initial.output_tokens == 512
                assert "Schema:" in first.content
            elif case == "stream":
                assert output.request.envelope == "sse"
            elif case == "relative":
                assert isinstance(output.request.destination, ClientRelativeEndpoint)
        output.request.body["max_tokens"] = 999
        if adapter.returned is not None:
            assert adapter.returned.body["max_tokens"] != 999
    assert initial == original
