"""Source-backed built-in extraction through framing, provider and shared extraction runs."""

import json
from copy import deepcopy
from typing import Literal

import pytest

from backend_logic.llm.providers.chat.response.contracts import Input
from backend_logic.llm.providers.chat.response.pipeline import Pipe
from backend_logic.llm.providers.chat.response.run import run
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.response.extract.contracts import ExtractedResponse, ExtractionError
from backend_logic.llm.response.extract.contracts import Input as ExtractionInput
from backend_logic.llm.response.extract.run import run as extract
from backend_logic.llm.transport.contracts import CapturedResponse, DecodedBytes, StatusCode
from backend_logic.llm.transport.envelope.contracts import EnvelopeError, JsonEnvelope
from backend_logic.llm.transport.envelope.contracts import Input as EnvelopeInput
from backend_logic.llm.transport.envelope.run import run as envelope
from backend_logic.storage.files import JsonValue

type Kind = Literal["deepseek", "llama_cpp"]


def document(content: JsonValue = "selected") -> dict[str, JsonValue]:
    return {"choices": [{"message": {"content": content}}]}


def extract_wire(value: JsonValue, kind: Kind) -> ExtractedResponse:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    wire = DecodedBytes(json.dumps(value, ensure_ascii=False).encode("utf-8"))
    framed = envelope(EnvelopeInput(CapturedResponse(StatusCode(200), (), wire), "json"))
    return extract(ExtractionInput(provider.name, framed), extractor=provider)


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize(
    "content", ["", " ", "ação — não normalizar", '{"speech":"oi"}', "not JSON"]
)
def test_selected_content_is_preserved_without_model_content_admission(
    kind: Kind, content: str
) -> None:
    actual = extract_wire(document(content), kind)
    assert actual.content == content
    assert actual.usage is None
    assert actual.cache_hit_tokens is None
    assert actual.cache_miss_tokens is None


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("finish", [None, "stop", "length", "content_filter", "unknown"])
def test_first_choice_wins_without_finish_or_refusal_policy(kind: Kind, finish: JsonValue) -> None:
    value: JsonValue = {
        "choices": [
            {
                "message": {"content": "", "refusal": "ignored", "reasoning_content": "private"},
                "finish_reason": finish,
            },
            {"message": {"content": "must not replace the empty first choice"}},
            False,
        ],
        "usage": {},
    }
    actual = extract_wire(value, kind)
    assert actual.content == ""
    assert actual.usage == {}


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize(
    "value",
    [
        None,
        False,
        7,
        "private malformed payload",
        [],
        {},
        {"choices": None},
        {"choices": {}},
        {"choices": []},
        {"choices": [None]},
        {"choices": [False]},
        {"choices": ["private candidate"]},
        {"choices": [{}]},
        {"choices": [{"message": None}]},
        {"choices": [{"message": []}]},
        {"choices": [{"message": {}}]},
        {"choices": [{"message": {"content": None}}]},
        {"choices": [{"message": {"content": False}}]},
        {"choices": [{"message": {"content": 5}}]},
        {"choices": [{"message": {"content": ["private candidate"]}}]},
        {"choices": [{"message": {"content": {"text": "not a string"}}}]},
        {
            "choices": [
                {"message": {"refusal": "private refusal"}},
                {"message": {"content": "later valid choice"}},
            ]
        },
        {"choices": [{"delta": {"content": "not a message"}}]},
    ],
)
def test_malformed_shape_never_promotes_other_candidates(kind: Kind, value: JsonValue) -> None:
    with pytest.raises(ExtractionError) as caught:
        extract_wire(value, kind)
    assert caught.value.code == "invalid_envelope"
    assert str(caught.value) == "invalid_envelope"


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("usage", [None, False, [], [1], "unrecognized", 0, 2.5])
def test_nonobject_usage_is_unavailable_not_empty_or_zero(kind: Kind, usage: JsonValue) -> None:
    value = document()
    value["usage"] = usage
    actual = extract_wire(value, kind)
    assert actual.usage is None
    assert actual.cache_hit_tokens is None
    assert actual.cache_miss_tokens is None


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
def test_usage_is_detached_and_preserves_unknown_wire_members(kind: Kind) -> None:
    nested: dict[str, JsonValue] = {"values": [1, {"opaque": "preserve"}]}
    usage: dict[str, JsonValue] = {"nested": nested, "flag": True, "nullable": None}
    value = document()
    value["usage"] = usage
    original = deepcopy(value)
    actual = run(Input(JsonEnvelope(value), kind))
    assert value == original
    assert actual.usage == usage
    assert actual.usage is not usage
    nested["values"] = ["changed"]
    assert actual.usage == {
        "nested": {"values": [1, {"opaque": "preserve"}]},
        "flag": True,
        "nullable": None,
    }
    assert actual.usage is not None
    actual.usage["returned_only"] = 2
    assert "returned_only" not in usage


@pytest.mark.parametrize("invalid", [None, True, False, -1, 0.0, 3.5, "3", [], {}])
def test_deepseek_cache_fields_are_independent_and_invalid_is_not_zero(invalid: JsonValue) -> None:
    value = document()
    value["usage"] = {"prompt_cache_hit_tokens": invalid, "prompt_cache_miss_tokens": 0}
    actual = extract_wire(value, "deepseek")
    assert actual.cache_hit_tokens is None
    assert actual.cache_miss_tokens == 0
    value["usage"] = {"prompt_cache_hit_tokens": 3, "prompt_cache_miss_tokens": invalid}
    actual = extract_wire(value, "deepseek")
    assert actual.cache_hit_tokens == 3
    assert actual.cache_miss_tokens is None


def test_deepseek_does_not_impose_hit_miss_prompt_relationship() -> None:
    value = document()
    value["usage"] = {
        "prompt_cache_hit_tokens": 100,
        "prompt_cache_miss_tokens": 200,
        "prompt_tokens": 1,
    }
    actual = extract_wire(value, "deepseek")
    assert (actual.cache_hit_tokens, actual.cache_miss_tokens) == (100, 200)


@pytest.mark.parametrize(
    ("prompt", "hit", "expected_hit", "expected_miss"),
    [
        (10, 3, 3, 7),
        (0, 0, 0, 0),
        (3, 3, 3, 0),
        (2, 3, 3, None),
        (None, 3, 3, None),
        (True, 0, 0, None),
        (-1, 0, 0, None),
        (10.0, 3, 3, None),
        ("10", 3, 3, None),
        (10, None, None, None),
        (10, True, None, None),
        (10, False, None, None),
        (10, -1, None, None),
        (10, 3.0, None, None),
        (10, "3", None, None),
    ],
)
def test_llama_derives_miss_only_from_valid_ordered_counts(
    prompt: JsonValue,
    hit: JsonValue,
    expected_hit: int | None,
    expected_miss: int | None,
) -> None:
    value = document()
    value["usage"] = {"prompt_tokens": prompt, "prompt_tokens_details": {"cached_tokens": hit}}
    actual = extract_wire(value, "llama_cpp")
    assert actual.cache_hit_tokens == expected_hit
    assert actual.cache_miss_tokens == expected_miss


@pytest.mark.parametrize("details", [None, [], False, 5, "wrong", {}])
def test_llama_missing_details_never_becomes_all_miss(details: JsonValue) -> None:
    value = document()
    value["usage"] = {
        "prompt_tokens": 10,
        "prompt_tokens_details": details,
        "prompt_cache_hit_tokens": 2,
        "prompt_cache_miss_tokens": 8,
    }
    actual = extract_wire(value, "llama_cpp")
    assert actual.cache_hit_tokens is None
    assert actual.cache_miss_tokens is None


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize(
    "wire",
    [
        b"data: [DONE]\n\n",
        b'data: {"choices":[{"message":{"content":"candidate"},"finish_reason":"stop"}]}\n\n'
        b"data: [DONE]\n\n",
    ],
)
def test_sse_framing_does_not_establish_builtin_provider_support(kind: Kind, wire: bytes) -> None:
    provider = DeepSeek() if kind == "deepseek" else Llama()
    framed = envelope(
        EnvelopeInput(CapturedResponse(StatusCode(200), (), DecodedBytes(wire)), "sse")
    )
    with pytest.raises(ExtractionError) as caught:
        extract(ExtractionInput(provider.name, framed), extractor=provider)
    assert caught.value.code == "invalid_envelope"


@pytest.mark.parametrize(
    ("wire", "mode", "code"),
    [(b"not-json", "json", "json"), (b"\xff", "json", "json"), (b"\xff", "sse", "utf8")],
)
def test_framing_failures_remain_transport_errors(
    wire: bytes, mode: Literal["json", "sse"], code: str
) -> None:
    with pytest.raises(EnvelopeError) as caught:
        framed = envelope(
            EnvelopeInput(CapturedResponse(StatusCode(200), (), DecodedBytes(wire)), mode)
        )
        run(Input(framed, "deepseek"))
    assert caught.value.code == code


def test_extraction_segment_requires_confirmed_stages_but_preserves_empty_content() -> None:
    empty = Pipe()
    with pytest.raises(RuntimeError):
        empty.read_content()
    pipe = Pipe.get(Input(JsonEnvelope(document("")), "deepseek"))
    with pytest.raises(RuntimeError):
        pipe.read_usage()
    with pytest.raises(RuntimeError):
        pipe.read_cache()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    pipe.read_content().read_usage()
    assert pipe.container.content == ""
    assert pipe.container.usage_read is True
    assert pipe.container.usage is None
    assert pipe.container.metrics_read is False
    with pytest.raises(RuntimeError):
        pipe.materialize()
    assert pipe.read_cache().materialize().content == ""
