"""Production schema encoding with admitted, finite synthetic trees only."""

from copy import deepcopy

import pytest

from backend_logic.llm.structured.schema.contracts import (
    AdmittedSchema,
    Annotation,
    ConstConstraint,
    Definition,
    EnumConstraint,
    ItemCount,
    TextLength,
)
from backend_logic.llm.structured.schema.encode.pipeline import Pipe
from backend_logic.llm.structured.schema.encode.run import run
from backend_logic.storage.files import JsonValue


def test_nested_schema_emits_every_keyword_without_mutating_input() -> None:
    caption = AdmittedSchema(
        Definition(
            types=("string", "null"),
            const=ConstConstraint(None),
            min_length=TextLength(0),
            max_length=TextLength(8),
            pattern="^á",
            title=Annotation("Texto"),
            description=Annotation("Vista pública"),
        )
    )
    count = AdmittedSchema(Definition(types="integer", minimum=0, maximum=9.5))
    initial = AdmittedSchema(
        Definition(
            types="object",
            properties={
                "caption": caption,
                "counts": AdmittedSchema(
                    Definition(
                        types="array",
                        items=count,
                        min_items=ItemCount(0),
                        max_items=ItemCount(2),
                    )
                ),
                "mode": AdmittedSchema(Definition(enum=EnumConstraint(("a", "a", None)))),
            },
            required=("caption", "counts"),
            additional=False,
        )
    )
    before = deepcopy(initial)
    expected: dict[str, JsonValue] = {
        "type": "object",
        "properties": {
            "caption": {
                "type": ["string", "null"],
                "const": None,
                "minLength": 0,
                "maxLength": 8,
                "pattern": "^á",
                "title": "Texto",
                "description": "Vista pública",
            },
            "counts": {
                "type": "array",
                "items": {"type": "integer", "minimum": 0, "maximum": 9.5},
                "minItems": 0,
                "maxItems": 2,
            },
            "mode": {"enum": ["a", "a", None]},
        },
        "required": ["caption", "counts"],
        "additionalProperties": False,
    }

    assert run(initial) == expected
    assert initial == before


def test_absence_differs_from_explicit_empty_false_zero_and_null() -> None:
    assert run(AdmittedSchema(Definition())) == {}
    initial = AdmittedSchema(
        Definition(
            types=("object",),
            enum=EnumConstraint(()),
            const=ConstConstraint(None),
            properties={},
            required=(),
            additional=True,
            min_items=ItemCount(0),
            max_items=ItemCount(0),
            min_length=TextLength(0),
            max_length=TextLength(0),
            pattern="",
            minimum=0,
            maximum=0,
            title=Annotation(""),
            description=Annotation(""),
        )
    )
    assert run(initial) == {
        "type": ["object"],
        "enum": [],
        "const": None,
        "properties": {},
        "required": [],
        "additionalProperties": True,
        "minItems": 0,
        "maxItems": 0,
        "minLength": 0,
        "maxLength": 0,
        "pattern": "",
        "minimum": 0,
        "maximum": 0,
        "title": "",
        "description": "",
    }
    assert run(AdmittedSchema(Definition(const=ConstConstraint(False)))) == {"const": False}


def test_shared_child_and_additional_schema_encode_independently() -> None:
    child = AdmittedSchema(Definition(types="boolean", enum=EnumConstraint((True, False))))
    initial = AdmittedSchema(
        Definition(properties={"first": child, "second": child}, additional=child, items=child)
    )
    output = run(initial)
    expected_child: dict[str, JsonValue] = {"type": "boolean", "enum": [True, False]}
    assert output == {
        "properties": {"first": expected_child, "second": expected_child},
        "additionalProperties": expected_child,
        "items": expected_child,
    }
    properties = output["properties"]
    assert isinstance(properties, dict)
    first = properties["first"]
    assert isinstance(first, dict)
    first["title"] = "only this occurrence"
    assert properties["second"] == expected_child
    assert output["additionalProperties"] == expected_child
    assert output["items"] == expected_child
    assert child.title is None


def test_enum_and_const_literals_are_deeply_detached_between_runs() -> None:
    literal: JsonValue = {"nested": [{"label": "á", "values": [1, 1.0, True, None]}]}
    initial = AdmittedSchema(
        Definition(enum=EnumConstraint((literal,)), const=ConstConstraint(literal))
    )
    before = deepcopy(initial)
    first = run(initial)
    second = run(initial)
    enum = first["enum"]
    assert isinstance(enum, list)
    member = enum[0]
    assert isinstance(member, dict)
    nested = member["nested"]
    assert isinstance(nested, list)
    entry = nested[0]
    assert isinstance(entry, dict)
    entry["label"] = "changed enum"
    const = first["const"]
    assert isinstance(const, dict)
    assert const == literal
    const["nested"] = []
    assert initial == before
    assert second == {"enum": [literal], "const": literal}


def test_incomplete_pipeline_cannot_publish_even_an_empty_document() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="admitted input"):
        pipe.emit_local()
    with pytest.raises(RuntimeError, match="local output"):
        pipe.encode_children()
    with pytest.raises(RuntimeError, match="completed local and child output"):
        pipe.materialize()

    pipe = Pipe.get(AdmittedSchema(Definition(properties={})))
    with pytest.raises(RuntimeError, match="local output"):
        pipe.encode_children()
    assert pipe.emit_local() is pipe
    assert pipe.container.document == {}
    with pytest.raises(RuntimeError, match="completed local and child output"):
        pipe.materialize()
    assert pipe.encode_children() is pipe
    assert pipe.materialize() == {"properties": {}}
    assert pipe.materialize() is pipe.container.document


def test_reemission_invalidates_previous_child_completion() -> None:
    initial = AdmittedSchema(
        Definition(properties={"count": AdmittedSchema(Definition(types="integer"))})
    )
    pipe = Pipe.get(initial).emit_local().encode_children()
    original = pipe.materialize()
    pipe.emit_local()
    assert pipe.container.document == {}
    assert pipe.container.children_encoded is None
    with pytest.raises(RuntimeError, match="completed local and child output"):
        pipe.materialize()
    assert pipe.encode_children().materialize() == original
    assert pipe.container.document is not original
