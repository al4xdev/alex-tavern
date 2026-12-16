"""The source heuristic measures a declared prompt stage, never admits context capacity."""

from typing import Literal

import httpx
import pytest
from test_source_counting_connections import Sink, source_input

from backend_logic.llm.call.run import run as call
from backend_logic.llm.estimate.contracts import CharacterCount, EstimatedTokens, PromptEstimate
from backend_logic.llm.estimate.pipeline import Pipe
from backend_logic.llm.estimate.run import run
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.request.contracts import Message, MessageError
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.storage.files import JsonValue


@pytest.mark.parametrize(
    ("contents", "characters", "tokens"),
    [
        ((), 0, 0),
        (("",), 0, 0),
        (("a",), 1, 0),
        (("abc", "de"), 5, 1),
        (("aaa", "bbb", "cc"), 8, 2),
        (("ação", "😀", "e\u0301"), 7, 1),
        (("\n\t\r ",), 4, 1),
        (("abcdefg",), 7, 1),
        (("abcdefgh",), 8, 2),
    ],
)
def test_unicode_characters_are_summed_before_a_single_floor(
    contents: tuple[str, ...], characters: int, tokens: int
) -> None:
    messages = tuple(Message("user", content) for content in contents)
    actual = run(messages)
    assert actual == PromptEstimate(CharacterCount(characters), EstimatedTokens(tokens))
    assert actual.basis == "content_characters_div4"
    assert tuple(message.content for message in messages) == contents


def test_roles_do_not_add_template_or_message_framing_overhead() -> None:
    messages = (
        Message("system", "a"),
        Message("developer", "b"),
        Message("user", "c"),
        Message("assistant", "d"),
    )
    actual = run(messages)
    assert actual.characters == 4 and actual.tokens == 1
    assert run((Message("user", "abcd"),)) == actual


@pytest.mark.parametrize("bad", [None, False, 1, 2.5, [], {}, {"text": "not typed content"}])
def test_nontext_content_is_rejected_not_stringified(bad: JsonValue) -> None:
    malformed = Message("user", "original")
    object.__setattr__(malformed, "content", bad)
    pipe = Pipe.get((Message("system", "already counted"), malformed))
    with pytest.raises(MessageError) as caught:
        pipe.measure()
    assert str(caught.value) == "Invalid provider message data or instruction content"
    assert pipe.container.characters is None and pipe.container.tokens is None


def test_valid_measurement_segment_and_stage_guards() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError):
        pipe.measure()
    with pytest.raises(RuntimeError):
        pipe.approximate()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    pipe.container.characters = CharacterCount(11)
    assert pipe.approximate().materialize() == PromptEstimate(
        CharacterCount(11), EstimatedTokens(2)
    )


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("mode", ["text", "object", "schema"])
async def test_actual_call_evidence_estimates_effective_messages_not_native_schema_or_capacity(
    kind: Literal["deepseek", "llama_cpp"], mode: Literal["text", "object", "schema"]
) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    initial, expected_messages = source_input(provider, mode)
    sink = Sink()
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        assert [record.phase for record in sink.records] == ["pre_credentials", "pre_dispatch"]
        payload: JsonValue = {"choices": [{"message": {"content": "" if mode == "text" else "{}"}}]}
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await call(initial, registry=Registry((provider,)), client=client, sink=sink)
    assert len(sent) == result.recovery.attempt_count == 1
    expected_characters = sum(len(message.content) for message in expected_messages)
    for record in sink.records:
        assert record.request.effective_messages == expected_messages
        assert record.input_estimate == PromptEstimate(
            CharacterCount(expected_characters), EstimatedTokens(expected_characters // 4)
        )
    assert sink.records[-1].request.model == "outside-catalog"
    assert initial.target.defaults.provider.settings.context_max == 8
    assert sink.records[-1].input_estimate.tokens > 8  # Observation, not a context gate.
    if mode == "schema":
        schema_instruction = "Return only one JSON object that conforms exactly to this JSON Schema"
        assert (schema_instruction in expected_messages[0].content) is (kind == "deepseek")
    assert sink.records[-1].request.output_tokens == (8192 if kind == "deepseek" else 32)
