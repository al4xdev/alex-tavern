"""Model content ingestion through real structured schema/value admission, offline."""

import json
import math
from collections.abc import Callable
from copy import deepcopy

import pytest

from backend_logic.llm.request.contracts import JsonObject, JsonSchema, SchemaName, Text
from backend_logic.llm.response.extract.contracts import ProviderContent
from backend_logic.llm.response.parse import run as parsing
from backend_logic.llm.response.parse.contracts import ContentError, Input, TextOutput
from backend_logic.llm.response.parse.pipeline import Pipe
from backend_logic.llm.structured.admit.contracts import ObjectOutput, RootShapeError, ValueOutput
from backend_logic.llm.structured.schema.decode import run as schema_decoding
from backend_logic.llm.structured.value.contracts import ValueValidationError
from backend_logic.storage.files import JsonValue


def schema_input(content: str, definition: JsonValue) -> Input:
    return Input(
        ProviderContent(content),
        JsonSchema(SchemaName("fixture"), schema_decoding.run(definition)),
    )


def test_object_preserves_raw_text_unicode_numbers_and_duplicate_last_value() -> None:
    raw = (
        ' {"speech":"  Olá — crua – escrita\\n雪 ","same":"old",'
        '"same":null,"integer":9007199254740993,"floating":1.0,'
        '"negative_zero":-0.0,"bool":true,"nested":[false,{"s":"NaN"}]} '
    )
    initial = Input(ProviderContent(raw), JsonObject())
    before = deepcopy(initial)
    result = parsing.run(initial)
    assert isinstance(result, ObjectOutput)
    assert result.value == {
        "speech": "  Olá — crua – escrita\n雪 ",
        "same": None,
        "integer": 9007199254740993,
        "floating": 1.0,
        "negative_zero": -0.0,
        "bool": True,
        "nested": [False, {"s": "NaN"}],
    }
    assert type(result.value["integer"]) is int
    assert type(result.value["floating"]) is float
    negative_zero = result.value["negative_zero"]
    assert isinstance(negative_zero, float) and math.copysign(1.0, negative_zero) == -1.0
    assert result.checked_schema is None and initial == before


def test_schema_object_uses_actual_definition_and_recursive_value_admission() -> None:
    initial = schema_input(
        '{"speech":"raw — prose", "items":[1,2]}',
        {
            "type": "object",
            "properties": {
                "speech": {"type": "string", "minLength": 1},
                "items": {"type": "array", "items": {"type": "integer", "minimum": 1}},
            },
            "required": ["speech", "items"],
            "additionalProperties": False,
        },
    )
    before = deepcopy(initial)
    result = parsing.run(initial)
    assert isinstance(result, ValueOutput)
    assert result.value == {"speech": "raw — prose", "items": [1, 2]}
    assert isinstance(initial.response, JsonSchema)
    assert result.checked_schema is initial.response.definition and initial == before


@pytest.mark.parametrize(
    ("raw", "definition", "expected"),
    [
        ("[1,2]", {"type": "array", "items": {"type": "integer"}}, [1, 2]),
        ("null", {"type": "null"}, None),
        ('" — unchanged – "', {"type": "string"}, " — unchanged – "),
        ("1", {"type": "integer"}, 1),
        ("1.0", {"type": "number"}, 1.0),
        ("true", {"type": "boolean"}, True),
        # Source enum/const Python equality remains the child validator's authority.
        ("true", {"enum": [1]}, True),
        ("false", {"const": 0}, False),
        ('{"x":true}', {"enum": [{"x": 1}]}, {"x": True}),
    ],
)
def test_schema_can_admit_nonobject_roots_and_inherited_comparisons(
    raw: str,
    definition: JsonValue,
    expected: JsonValue,
) -> None:
    initial = schema_input(raw, definition)
    result = parsing.run(initial)
    assert isinstance(result, ValueOutput) and result.value == expected


@pytest.mark.parametrize("raw", ["null", "[]", '"text"', "1", "true"])
def test_json_object_rejects_nonobject_without_coercion(raw: str) -> None:
    pipe = Pipe.get(Input(ProviderContent(raw), JsonObject())).decode_content()
    assert pipe.container.decoded is not None
    with pytest.raises(RootShapeError):
        pipe.admit_content()
    assert pipe.container.output is None


@pytest.mark.parametrize(
    ("raw", "definition"),
    [
        ("true", {"type": "integer"}),
        ("true", {"type": "number"}),
        ("1.0", {"type": "integer"}),
        (
            '{"values":[true]}',
            {
                "type": "object",
                "properties": {
                    "values": {"type": "array", "items": {"type": "integer"}},
                },
            },
        ),
    ],
)
def test_child_schema_failure_is_not_reclassified_as_json_failure(
    raw: str,
    definition: JsonValue,
) -> None:
    initial = schema_input(raw, definition)
    before = deepcopy(initial)
    pipe = Pipe.get(initial).decode_content()
    with pytest.raises(ValueValidationError) as failed:
        pipe.admit_content()
    assert failed.value.code == "type"
    assert pipe.container.decoded is not None and pipe.container.output is None
    assert initial == before


@pytest.mark.parametrize("raw", ["", "  ", "SECRET", '```json\n{"x":1}\n```', "{} {}", '{"x":}'])
def test_invalid_json_and_fences_fail_closed_with_fixed_error(raw: str) -> None:
    initial = Input(ProviderContent(raw), JsonObject())
    pipe = Pipe.get(initial)
    with pytest.raises(ContentError) as failed:
        pipe.decode_content()
    assert failed.value.code == "json" and str(failed.value) == "json"
    assert repr(failed.value) == "ContentError('json')"
    assert failed.value.__suppress_context__
    assert pipe.container.decoded is None and pipe.container.output is None
    assert initial.content == raw


@pytest.mark.parametrize(
    "raw",
    ["NaN", "Infinity", "-Infinity", "1e99999", '{"x":[1, -1e99999]}', '[{"x":NaN}]'],
)
def test_rejects_nonfinite_values_before_decoded_json(raw: str) -> None:
    initial = schema_input(raw, {})
    pipe = Pipe.get(initial)
    with pytest.raises(ContentError) as failed:
        pipe.decode_content()
    assert failed.value.code == "nonfinite"
    assert str(failed.value) == "nonfinite"
    assert pipe.container.decoded is None and pipe.container.output is None


@pytest.mark.parametrize("raw", ["", "  ", "raw — prose – intact", "NaN", "```json\n{}\n```"])
def test_text_bypasses_json_decoder_and_preserves_even_empty_content(
    monkeypatch: pytest.MonkeyPatch,
    raw: str,
) -> None:
    def forbidden(content: str) -> object:
        pytest.fail("Text must not enter JSON ingestion")

    monkeypatch.setattr(json, "loads", forbidden)
    initial = Input(ProviderContent(raw), Text())
    assert parsing.run(initial) == TextOutput(ProviderContent(raw))


def test_loads_is_called_exactly_once_and_admission_reuses_decoded_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original: Callable[[str], object] = json.loads
    calls: list[str] = []

    def counting(content: str) -> object:
        calls.append(content)
        return original(content)

    monkeypatch.setattr(json, "loads", counting)
    initial = schema_input('{"x":[null, true]}', {"type": "object"})
    pipe = Pipe.get(initial).decode_content().admit_content()
    result = pipe.materialize()
    assert isinstance(result, ValueOutput) and pipe.container.decoded is not None
    assert result.value is pipe.container.decoded.value
    assert calls == [initial.content]


def test_deeper_than_128_is_not_a_new_application_depth_limit() -> None:
    depth = 160
    initial = schema_input("[" * depth + "null" + "]" * depth, {})
    result = parsing.run(initial)
    assert isinstance(result, ValueOutput)
    value = result.value
    for _ in range(depth):
        assert isinstance(value, list) and len(value) == 1
        value = value[0]
    assert value is None


def test_injected_decoder_recursion_failure_becomes_fixed_depth_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Decoder limits are implementation-dependent; classify its error, not a quota.
    def failed_decoder(content: str) -> object:
        raise RecursionError("private decoder failure")

    monkeypatch.setattr(json, "loads", failed_decoder)
    pipe = Pipe.get(schema_input("[]", {}))
    with pytest.raises(ContentError) as failed:
        pipe.decode_content()
    assert failed.value.code == "depth" and str(failed.value) == "depth"
    assert pipe.container.decoded is None


def test_ingestion_recursion_failure_also_becomes_depth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A fault injected at ingestion, not a synthetic nesting quota or cyclic JSON.
    def failed_guard(value: object) -> bool:
        raise RecursionError("private guard failure")

    monkeypatch.setattr(
        "backend_logic.llm.response.parse.pipeline._finite_json",
        failed_guard,
    )
    pipe = Pipe.get(Input(ProviderContent("{}"), JsonObject()))
    with pytest.raises(ContentError) as failed:
        pipe.decode_content()
    assert failed.value.code == "depth" and pipe.container.decoded is None


@pytest.mark.parametrize("library_value", [(1, 2), {1: "secret"}, object()])
def test_unknown_library_shape_is_safe_internal_failure_not_json_repair(
    monkeypatch: pytest.MonkeyPatch,
    library_value: object,
) -> None:
    def unexpected(content: str) -> object:
        return library_value

    monkeypatch.setattr(json, "loads", unexpected)
    pipe = Pipe.get(Input(ProviderContent("SECRET"), JsonObject()))
    with pytest.raises(RuntimeError, match="^JSON decoder returned an unsupported value$"):
        pipe.decode_content()
    assert pipe.container.decoded is None and pipe.container.output is None


def test_generic_decoder_value_error_is_not_camouflaged_as_retryable_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defect = ValueError("decoder-internal")

    def broken(content: str) -> object:
        raise defect

    monkeypatch.setattr(json, "loads", broken)
    pipe = Pipe.get(Input(ProviderContent("{}"), JsonObject()))
    with pytest.raises(ValueError) as failed:
        pipe.decode_content()
    assert failed.value is defect and not isinstance(failed.value, ContentError)
    assert pipe.container.decoded is None


@pytest.mark.parametrize("missing", [True, False])
def test_decode_requires_input_and_structured_contract(missing: bool) -> None:
    pipe = Pipe() if missing else Pipe.get(Input(ProviderContent("{}"), Text()))
    with pytest.raises(RuntimeError, match="structured response contract"):
        pipe.decode_content()
    assert pipe.container.decoded is None and pipe.container.output is None
