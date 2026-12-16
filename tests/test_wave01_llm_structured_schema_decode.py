"""Source-derived schema cases run the production decoder without replacing leaves."""

from copy import deepcopy

import pytest

from backend_logic.llm.structured.schema.contracts import (
    AdmittedSchema,
    Annotation,
    ConstConstraint,
    Definition,
    DefinitionError,
    DefinitionIdentity,
    EnumConstraint,
    ErrorCode,
    ItemCount,
    TextLength,
)
from backend_logic.llm.structured.schema.decode.pipeline import Pipe
from backend_logic.llm.structured.schema.decode.run import run
from backend_logic.storage.files import JsonValue


def test_recursive_schema_preserves_all_supported_fields() -> None:
    document: dict[str, JsonValue] = {
        "type": "object",
        "required": ["caption", "counts", "caption", "not_declared"],
        "properties": {
            "caption": {
                "type": ["string", "null", "string"],
                "enum": [None, "á", "á"],
                "const": None,
                "minLength": 0,
                "maxLength": 8,
                "pattern": "^á",
                "title": "Texto",
                "description": "Vista pública",
            },
            "counts": {
                "type": "array",
                "minItems": 0,
                "maxItems": 2,
                "items": {"type": "integer", "minimum": -1, "maximum": 9.5},
            },
        },
        "additionalProperties": {"type": "boolean"},
        "title": "Observações",
    }
    original = deepcopy(document)
    decoded = run(document)
    assert decoded == Definition(
        keyword_order=("type", "required", "properties", "additionalProperties", "title"),
        types="object",
        required=("caption", "counts", "caption", "not_declared"),
        properties={
            "caption": AdmittedSchema(
                Definition(
                    types=("string", "null", "string"),
                    enum=EnumConstraint((None, "á", "á")),
                    const=ConstConstraint(None),
                    min_length=TextLength(0),
                    max_length=TextLength(8),
                    pattern="^á",
                    title=Annotation("Texto"),
                    description=Annotation("Vista pública"),
                    keyword_order=(
                        "type",
                        "enum",
                        "const",
                        "minLength",
                        "maxLength",
                        "pattern",
                        "title",
                        "description",
                    ),
                )
            ),
            "counts": AdmittedSchema(
                Definition(
                    types="array",
                    min_items=ItemCount(0),
                    max_items=ItemCount(2),
                    items=AdmittedSchema(
                        Definition(
                            types="integer",
                            minimum=-1,
                            maximum=9.5,
                            keyword_order=("type", "minimum", "maximum"),
                        )
                    ),
                    keyword_order=("type", "minItems", "maxItems", "items"),
                )
            ),
        },
        additional=AdmittedSchema(Definition(types="boolean", keyword_order=("type",))),
        title=Annotation("Observações"),
    )
    assert document == original


@pytest.mark.parametrize(
    "kind", ["object", "array", "string", "null", "boolean", "integer", "number"]
)
def test_scalar_and_singleton_union_type_forms_are_distinct(kind: str) -> None:
    assert run({"type": kind}).types == kind
    assert run({"type": [kind]}).types == (kind,)


def test_empty_absent_nullable_and_explicit_constraints_remain_distinct() -> None:
    assert run({}) == Definition()
    assert run(
        {
            "type": None,
            "enum": None,
            "properties": None,
            "required": None,
            "additionalProperties": None,
            "items": None,
            "minItems": None,
            "minLength": None,
            "minimum": None,
            "pattern": None,
            "title": None,
            "description": None,
        }
    ) == Definition(
        title=Annotation(None),
        description=Annotation(None),
        keyword_order=(
            "type",
            "enum",
            "properties",
            "required",
            "additionalProperties",
            "items",
            "minItems",
            "minLength",
            "minimum",
            "pattern",
            "title",
            "description",
        ),
    )
    assert run(
        {
            "enum": [],
            "properties": {},
            "required": [],
            "additionalProperties": True,
            "const": None,
            "title": "",
            "description": "",
        }
    ) == Definition(
        enum=EnumConstraint(()),
        properties={},
        required=(),
        additional=True,
        const=ConstConstraint(None),
        title=Annotation(""),
        description=Annotation(""),
        keyword_order=(
            "enum",
            "properties",
            "required",
            "additionalProperties",
            "const",
            "title",
            "description",
        ),
    )
    assert run({"additionalProperties": False}).additional is False
    assert run({"additionalProperties": {}}).additional == Definition()


def test_literals_are_detached_without_changing_python_comparison_values() -> None:
    values: list[JsonValue] = [True, 1, 1.0, None, {"items": ["original"]}]
    constant: dict[str, JsonValue] = {"values": values}
    decoded = run({"enum": values, "const": constant})
    assert decoded.enum == EnumConstraint((True, 1, 1.0, None, {"items": ["original"]}))
    assert decoded.const == ConstConstraint({"values": values})
    values.append("later")
    constant["extra"] = False
    nested = values[4]
    assert isinstance(nested, dict)
    nested["items"] = ["changed"]
    assert decoded.enum == EnumConstraint((True, 1, 1.0, None, {"items": ["original"]}))
    assert decoded.const == ConstConstraint(
        {
            "values": [True, 1, 1.0, None, {"items": ["original"]}],
        }
    )


def test_shared_siblings_are_independently_detached_not_mistaken_for_cycles() -> None:
    shared: dict[str, JsonValue] = {"const": {"labels": ["one"]}}
    decoded = run({"properties": {"a": shared, "b": shared}, "items": shared})
    assert decoded.properties is not None
    first = decoded.properties["a"]
    second = decoded.properties["b"]
    assert first == second == decoded.items
    assert first is not second and first is not decoded.items
    assert first.const is not None and isinstance(first.const.value, dict)
    first.const.value["labels"] = ["changed"]
    assert second.const == ConstConstraint({"labels": ["one"]})
    assert shared == {"const": {"labels": ["one"]}}


@pytest.mark.parametrize(
    ("document", "code"),
    [
        (None, "invalid_definition"),
        ([], "invalid_definition"),
        (False, "invalid_definition"),
        ({"$ref": "private-reference"}, "unsupported_keyword"),
        ({"anyOf": []}, "unsupported_keyword"),
        ({"type": []}, "invalid_type"),
        ({"type": ["string", None]}, "invalid_type"),
        ({"type": "unsupported-private-type"}, "invalid_type"),
        ({"type": True}, "invalid_type"),
        ({"enum": {}}, "invalid_constraint"),
        ({"properties": []}, "invalid_constraint"),
        ({"properties": {"private-key": None}}, "invalid_constraint"),
        ({"required": "private-key"}, "invalid_constraint"),
        ({"required": [1]}, "invalid_constraint"),
        ({"additionalProperties": 1}, "invalid_constraint"),
        ({"items": []}, "invalid_constraint"),
        ({"pattern": 3}, "invalid_constraint"),
        ({"pattern": "[private-pattern"}, "invalid_pattern"),
    ],
)
def test_invalid_shapes_have_safe_classified_failures(document: JsonValue, code: ErrorCode) -> None:
    with pytest.raises(DefinitionError) as caught:
        run(document)
    assert caught.value.code == code
    assert str(caught.value) == code


@pytest.mark.parametrize("keyword", ["minItems", "maxItems", "minLength", "maxLength"])
@pytest.mark.parametrize("value", [True, -1, 1.0, "1"])
def test_counts_reject_boolean_negative_and_nonintegers(keyword: str, value: JsonValue) -> None:
    with pytest.raises(DefinitionError, match="^invalid_constraint$"):
        run({keyword: value})


@pytest.mark.parametrize("keyword", ["minimum", "maximum"])
@pytest.mark.parametrize("value", [False, "1", [], float("inf"), float("-inf"), float("nan")])
def test_bounds_require_finite_nonboolean_numbers(keyword: str, value: JsonValue) -> None:
    with pytest.raises(DefinitionError, match="^invalid_constraint$"):
        run({keyword: value})


@pytest.mark.parametrize(
    ("lower", "upper"),
    [
        ("minItems", "maxItems"),
        ("minLength", "maxLength"),
        ("minimum", "maximum"),
    ],
)
@pytest.mark.parametrize(("minimum", "maximum"), [(2, 1), (None, 1), (1, None), (None, None)])
def test_malformed_paired_bounds_fail_without_python_comparison_errors(
    lower: str,
    upper: str,
    minimum: JsonValue,
    maximum: JsonValue,
) -> None:
    with pytest.raises(DefinitionError, match="^invalid_constraint$"):
        run({lower: minimum, upper: maximum})


def test_zero_equal_bounds_and_arbitrary_precision_integers() -> None:
    huge = 10**1000
    assert run(
        {
            "minItems": 0,
            "maxItems": 0,
            "minLength": 0,
            "maxLength": 0,
            "minimum": huge,
            "maximum": huge,
        }
    ) == Definition(
        min_items=ItemCount(0),
        max_items=ItemCount(0),
        min_length=TextLength(0),
        max_length=TextLength(0),
        minimum=huge,
        maximum=huge,
        keyword_order=("minItems", "maxItems", "minLength", "maxLength", "minimum", "maximum"),
    )


@pytest.mark.parametrize("keyword", ["const", "enum"])
def test_nonfinite_nested_literals_are_not_admitted(keyword: str) -> None:
    with pytest.raises(DefinitionError, match="^invalid_constraint$"):
        run({keyword: [{"private": float("nan")}]})


@pytest.mark.parametrize(
    "keyword", ["items", "additionalProperties", "properties", "const", "enum"]
)
def test_cycles_fail_explicitly(keyword: str) -> None:
    document: dict[str, JsonValue] = {}
    if keyword == "properties":
        document[keyword] = {"self": document}
    elif keyword == "enum":
        document[keyword] = [document]
    else:
        document[keyword] = document
    with pytest.raises(DefinitionError, match="^cyclic_definition$"):
        run(document)


def test_literal_list_cycle_and_explicit_schema_ancestors() -> None:
    cyclic: list[JsonValue] = []
    cyclic.append(cyclic)
    with pytest.raises(DefinitionError, match="^cyclic_definition$"):
        run({"const": cyclic})
    document: dict[str, JsonValue] = {}
    with pytest.raises(DefinitionError, match="^cyclic_definition$"):
        run(document, ancestors=frozenset({DefinitionIdentity(id(document))}))


def test_materialize_requires_completed_children_and_child_failure_cannot_brand_root() -> None:
    empty = Pipe()
    with pytest.raises(RuntimeError, match="completed child admission"):
        empty.materialize()
    with pytest.raises(RuntimeError, match="requires local definition"):
        empty.decode_children()
    pipe = Pipe.get({"properties": {"bad": {"unsupported": True}}})
    pipe.read_local(ancestors=frozenset())
    with pytest.raises(RuntimeError, match="completed child admission"):
        pipe.materialize()
    with pytest.raises(DefinitionError, match="^unsupported_keyword$"):
        pipe.decode_children()
    assert pipe.container.children_decoded is None
    with pytest.raises(RuntimeError, match="completed child admission"):
        pipe.materialize()


def test_readmission_failure_clears_prior_success_state() -> None:
    document: dict[str, JsonValue] = {"type": "string"}
    pipe = Pipe.get(document).read_local(ancestors=frozenset()).decode_children()
    assert pipe.materialize().types == "string"
    document["type"] = "bad"
    with pytest.raises(DefinitionError, match="^invalid_type$"):
        pipe.read_local(ancestors=frozenset())
    with pytest.raises(RuntimeError, match="completed child admission"):
        pipe.materialize()


@pytest.mark.parametrize("keyword", ["title", "description"])
@pytest.mark.parametrize("value", [1, False, [], {}])
def test_nontext_annotations_preserve_source_literal_data(
    keyword: str,
    value: JsonValue,
) -> None:
    decoded = run({keyword: value})
    assert (decoded.title if keyword == "title" else decoded.description) == Annotation(value)
    assert decoded.keyword_order == (keyword,)
