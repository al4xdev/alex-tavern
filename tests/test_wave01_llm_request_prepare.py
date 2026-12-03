"""Production preparation with pure typed adapter/schema-child boundaries only."""

from asyncio import CancelledError
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Literal

import pytest

from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    ClientRelativeEndpoint,
    Fresh,
    JsonObject,
    JsonSchema,
    JsonSchemaEnvelope,
    Message,
    PreparationError,
    PreparedRequest,
    Recorded,
    RequestBody,
    SchemaName,
    Text,
)
from backend_logic.llm.request.prepare.pipeline import Pipe
from backend_logic.llm.request.prepare.run import run
from backend_logic.llm.request.schema_envelope.encode import pipeline as encoding
from backend_logic.llm.structured.schema.contracts import (
    AdmittedSchema,
    Definition,
    SchemaDocument,
)
from backend_logic.llm.target.contracts import ApiBase, EffectiveTarget, ModelName
from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.storage.files import JsonValue


def target() -> EffectiveTarget:
    return EffectiveTarget(ProviderId("fixture"), ModelName("model"), ApiBase(""), False)


def fresh(*, messages: tuple[Message, ...] = (), language: str = "") -> Fresh:
    return Fresh(target(), messages, Text(), TokenCount(512), language)


def recorded() -> Recorded:
    effective = target()
    messages = (Message("developer", "Already adapted\n"), Message("user", "Olá"))
    body = RequestBody(
        {
            "model": effective.model,
            "messages": [{"role": item.role, "content": item.content} for item in messages],
            "max_tokens": 1024,
            "stream": True,
            "opaque": {"preserve": [0, False, None, {"unicode": "ç"}]},
        }
    )
    return Recorded(
        effective,
        PreparedRequest(
            effective,
            ClientRelativeEndpoint("/v1/chat/completions"),
            body,
            messages,
            TokenCount(1024),
            "sse",
        ),
        JsonObject(),
    )


@dataclass
class Adapter:
    name: ProviderId = ProviderId("fixture")
    failure: Literal["none", "prepare", "verify", "body", "target", "cancel"] = "none"
    fallback: bool = False
    preparations: list[AdapterInput] = field(default_factory=list)
    verifications: list[PreparedRequest] = field(default_factory=list)
    candidate: PreparedRequest | None = None

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        self.preparations.append(initial)
        if self.failure == "prepare":
            raise ValueError("private preparation detail")
        if self.failure == "cancel":
            raise CancelledError
        textual: list[Message] = []
        for item in initial.messages:
            assert isinstance(item, Message), "This finite adapter models only textual fixtures"
            textual.append(item)
        messages = tuple(textual)
        tokens = initial.output_tokens
        body: dict[str, JsonValue] = {"model": initial.target.model, "stream": False}
        if isinstance(initial.response, (JsonSchema, JsonSchemaEnvelope)):
            assert initial.schema_envelope is not None
            assert initial.schema_envelope["schema"] == {
                "type": "object",
                "additionalProperties": False,
            }
            if self.fallback:
                messages = (
                    Message("system", messages[0].content + "\nProvider schema instruction"),
                    *messages[1:],
                )
                tokens = TokenCount(8192)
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
        body["messages"] = [{"role": item.role, "content": item.content} for item in messages]
        body["max_tokens"] = tokens
        if self.failure == "body":
            body["model"] = "stale"
        effective = initial.target
        if self.failure == "target":
            effective = replace(effective, model=ModelName("stale"))
        self.candidate = PreparedRequest(
            effective,
            ClientRelativeEndpoint("/v1/chat/completions"),
            RequestBody(body),
            messages,
            tokens,
            "json",
        )
        return self.candidate

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        self.verifications.append(prepared)
        if self.failure == "verify":
            raise ValueError("private verification detail")
        if prepared.body["model"] != target.model:
            raise ValueError("private body mismatch")
        assert prepared.body["max_tokens"] == prepared.output_tokens
        assert prepared.body["stream"] is (prepared.envelope == "sse")
        expected: list[JsonValue] = []
        for item in prepared.effective_messages:
            assert isinstance(item, Message), "This finite verifier models only textual fixtures"
            expected.append({"role": item.role, "content": item.content})
        assert prepared.body["messages"] == expected


@pytest.mark.parametrize(
    ("messages", "language", "expected"),
    [
        ((), "", (Message("system", "- Punctuation."),)),
        (
            (Message("developer", "Rules"), Message("user", "Hello")),
            "Português",
            (
                Message("system", "- Always respond and write in Português.\n- Punctuation."),
                Message("developer", "Rules"),
                Message("user", "Hello"),
            ),
        ),
        (
            (
                Message("user", "Hello"),
                Message("system", "First  \n\t"),
                Message("system", "Second  "),
                Message("assistant", "Prior reply"),
            ),
            "",
            (
                Message("user", "Hello"),
                Message("system", "First\n- Punctuation."),
                Message("system", "Second  "),
                Message("assistant", "Prior reply"),
            ),
        ),
        (
            (Message("system", "First\n- Always respond and write in English.\n- Punctuation.  "),),
            "English",
            (Message("system", "First\n- Always respond and write in English.\n- Punctuation.  "),),
        ),
        (
            (Message("system", ""),),
            " ",
            (Message("system", "\n- Always respond and write in  .\n- Punctuation."),),
        ),
    ],
)
def test_instruction_content_order_and_exact_block_deduplication(
    messages: tuple[Message, ...], language: str, expected: tuple[Message, ...]
) -> None:
    initial = fresh(messages=messages, language=language)
    before = deepcopy(initial)
    pipe = Pipe.get(initial).instruct(punctuation_instruction="Punctuation.")
    assert pipe.container.messages == expected
    assert initial == before
    if messages:
        assert pipe.container.messages is not None
        for original in messages:
            assert all(original is not copied for copied in pipe.container.messages)


def test_real_fresh_run_retains_contract_and_detaches_adapter_body() -> None:
    initial = replace(
        fresh(messages=(Message("system", "Policy  \n"), Message("user", "Hello"))),
        response=JsonObject(),
    )
    adapter = Adapter()
    output = run(initial, adapter=adapter)
    assert output.response is initial.response
    assert output.request.effective_messages == (
        Message(
            "system",
            "Policy\n- Do not use Unicode em dash (U+2014) or en dash (U+2013) "
            "anywhere in your writing; use commas, periods, or parentheses instead.",
        ),
        Message("user", "Hello"),
    )
    assert len(adapter.preparations) == len(adapter.verifications) == 1
    assert adapter.preparations[0].target is initial.target
    assert adapter.preparations[0].response is initial.response
    assert adapter.candidate is not None
    assert output.request == adapter.candidate
    assert output.request is not adapter.candidate
    output.request.body["messages"] = []
    assert adapter.candidate.body["messages"] != []
    assert isinstance(initial.messages[0], Message)
    assert initial.messages[0].content == "Policy  \n"


@pytest.mark.parametrize("fallback", [False, True])
def test_schema_child_handoff_and_semantic_contract_survive_adaptation(
    fallback: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    schema = AdmittedSchema(Definition(types="object", additional=False))
    response = JsonSchema(SchemaName("scene"), schema)
    calls: list[AdmittedSchema] = []

    def encode(initial: AdmittedSchema) -> SchemaDocument:
        calls.append(initial)
        assert initial is schema
        return SchemaDocument({"type": "object", "additionalProperties": False})

    monkeypatch.setattr(encoding, "encode_definition", encode)
    adapter = Adapter(fallback=fallback)
    initial = replace(fresh(), response=response)
    output = run(initial, adapter=adapter)
    assert calls == [schema]
    assert output.response is response
    assert output.request.output_tokens == (8192 if fallback else 512)
    assert initial.output_tokens == 512
    if fallback:
        assert output.request.body["response_format"] == {"type": "json_object"}
        assert isinstance(output.request.effective_messages[0], Message)
        assert output.request.effective_messages[0].content.endswith("Provider schema instruction")


def test_schema_child_failure_aborts_before_adapter_preparation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = JsonSchema(SchemaName("scene"), AdmittedSchema(Definition(types="object")))

    def reject_schema(initial: AdmittedSchema) -> SchemaDocument:
        raise ValueError("synthetic schema child failure")

    monkeypatch.setattr(encoding, "encode_definition", reject_schema)
    adapter = Adapter()
    with pytest.raises(ValueError, match="synthetic schema child failure"):
        run(replace(fresh(), response=response), adapter=adapter)
    assert not adapter.preparations and not adapter.verifications


def test_recorded_run_keeps_exact_wire_values_without_encoding_or_adapting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial = replace(
        recorded(),
        response=JsonSchema(SchemaName("recorded"), AdmittedSchema(Definition(types="object"))),
    )
    before = deepcopy(initial)

    def forbid_encode(initial: AdmittedSchema) -> SchemaDocument:
        raise AssertionError("recorded requests must not encode schemas")

    monkeypatch.setattr(encoding, "encode_definition", forbid_encode)
    adapter = Adapter(failure="prepare")
    output = run(initial, adapter=adapter)
    assert not adapter.preparations
    assert len(adapter.verifications) == 1
    assert output.response is initial.response
    assert output.request == initial.request
    assert output.request is not initial.request
    assert output.request.body is not initial.request.body
    opaque = output.request.body["opaque"]
    assert isinstance(opaque, dict)
    nested = opaque["preserve"]
    assert isinstance(nested, list)
    nested.append("changed")
    assert initial == before
    assert isinstance(output.request.effective_messages[0], Message)
    assert output.request.effective_messages[0].role == "developer"
    assert isinstance(output.request.destination, ClientRelativeEndpoint)


def test_recorded_target_mismatch_fails_without_adaptation_or_verification() -> None:
    initial = recorded()
    request = replace(initial.request, target=replace(initial.target, model=ModelName("stale")))
    adapter = Adapter()
    with pytest.raises(PreparationError, match="^inconsistent_request$"):
        run(replace(initial, request=request), adapter=adapter)
    assert not adapter.preparations and not adapter.verifications


def test_independent_text_calls_do_not_share_prepared_state() -> None:
    initial = fresh(messages=(Message("user", "Hello"),))
    first = run(initial, adapter=Adapter())
    second = run(initial, adapter=Adapter())
    assert first == second
    assert isinstance(first.response, Text)
    first.request.body["messages"] = []
    assert second.request.body["messages"] != []
    assert initial.messages == (Message("user", "Hello"),)


def test_absolute_recorded_destination_is_preserved() -> None:
    initial = recorded()
    request = replace(initial.request, destination=AbsoluteEndpoint("https://fixture.invalid/chat"))
    output = run(replace(initial, request=request), adapter=Adapter())
    assert output.request.destination == request.destination


@pytest.mark.parametrize("budget", [0, -1, True, False])
def test_invalid_fresh_and_effective_budgets_fail_before_adapter_effects(budget: int) -> None:
    adapter = Adapter()
    with pytest.raises(PreparationError, match="^preparation_failed$"):
        run(replace(fresh(), output_tokens=TokenCount(budget)), adapter=adapter)
    assert not adapter.preparations and not adapter.verifications
    initial = recorded()
    request = replace(initial.request, output_tokens=TokenCount(budget))
    with pytest.raises(PreparationError, match="^inconsistent_request$"):
        run(replace(initial, request=request), adapter=adapter)
    assert not adapter.preparations and not adapter.verifications


@pytest.mark.parametrize("failure", ["prepare", "verify", "target", "body"])
def test_adapter_failures_abort_without_retry_or_sensitive_message(
    failure: Literal["prepare", "verify", "target", "body"],
) -> None:
    adapter = Adapter(failure=failure)
    with pytest.raises(PreparationError) as caught:
        run(fresh(), adapter=adapter)
    assert caught.value.code == (
        "preparation_failed" if failure == "prepare" else "inconsistent_request"
    )
    assert "private" not in str(caught.value)
    assert len(adapter.preparations) == 1
    assert len(adapter.verifications) == (1 if failure in {"verify", "body"} else 0)


def test_provider_mismatch_and_cancellation_are_not_silenced() -> None:
    adapter = Adapter(name=ProviderId("other"))
    with pytest.raises(PreparationError, match="^provider_mismatch$"):
        run(fresh(), adapter=adapter)
    assert not adapter.preparations and not adapter.verifications
    cancelled = Adapter(failure="cancel")
    with pytest.raises(CancelledError):
        run(fresh(), adapter=cancelled)
    assert len(cancelled.preparations) == 1
    assert not cancelled.verifications


def test_stage_preconditions_and_unverified_materialization_fail_explicitly() -> None:
    with pytest.raises(RuntimeError, match="fresh input"):
        Pipe.get(recorded()).instruct(punctuation_instruction="Punctuation.")
    with pytest.raises(RuntimeError, match="recorded input"):
        Pipe.get(fresh()).take_recorded()
    with pytest.raises(RuntimeError, match="prepared candidate"):
        Pipe().detach_candidate()
    with pytest.raises(RuntimeError, match="verified prepared request"):
        Pipe().materialize()
    pipe = Pipe.get(recorded()).take_recorded().detach_candidate()
    with pytest.raises(RuntimeError, match="verified prepared request"):
        pipe.materialize()
    adapter = Adapter()
    pipe.verify(adapter=adapter)
    first = pipe.materialize()
    second = pipe.materialize()
    assert first == second
    assert first.request is second.request
    assert len(adapter.verifications) == 1
