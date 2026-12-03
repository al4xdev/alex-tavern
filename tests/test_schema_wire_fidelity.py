"""Actual codec integration; source DeepSeek uses compact unsorted schema JSON."""

import json
from copy import deepcopy

import pytest

from backend_logic.llm.structured.schema.contracts import Annotation
from backend_logic.llm.structured.schema.decode.run import run as decode
from backend_logic.llm.structured.schema.encode.run import run as encode
from backend_logic.llm.structured.value.contracts import Input
from backend_logic.llm.structured.value.run import run as validate
from backend_logic.storage.files import JsonValue


@pytest.mark.parametrize(
    ("document", "wire"),
    [
        (
            {
                "description": {"notes": [1, None, False]},
                "maximum": 2.0,
                "minimum": 0,
                "type": "number",
                "title": [],
            },
            '{"description":{"notes":[1,null,false]},"maximum":2.0,"minimum":0,"type":"number","title":[]}',
        ),
        (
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
            },
            '{"type":null,"enum":null,"properties":null,"required":null,"additionalProperties":null,'
            '"items":null,"minItems":null,"minLength":null,"minimum":null,"pattern":null,"title":null,"description":null}',
        ),
        (
            {"maxLength": None, "maxItems": None, "maximum": None},
            '{"maxLength":null,"maxItems":null,"maximum":null}',
        ),
        (
            {
                "properties": {
                    "z": {"description": None, "const": {"b": 1, "a": [None]}},
                    "a": {"items": {"title": False, "type": ["string", "null"]}, "type": "array"},
                },
                "title": "Observações",
                "required": ["z"],
                "type": "object",
                "additionalProperties": {},
            },
            '{"properties":{"z":{"description":null,"const":{"b":1,"a":[null]}},'
            '"a":{"items":{"title":false,"type":["string","null"]},"type":"array"}},'
            '"title":"Observações","required":["z"],"type":"object","additionalProperties":{}}',
        ),
        (
            {
                "items": {},
                "properties": {},
                "const": None,
                "enum": [],
                "required": [],
                "additionalProperties": False,
            },
            '{"items":{},"properties":{},"const":null,"enum":[],"required":[],"additionalProperties":false}',
        ),
        ({}, "{}"),
    ],
)
def test_supported_schema_roundtrip_retains_exact_compact_wire(
    document: dict[str, JsonValue],
    wire: str,
) -> None:
    original = deepcopy(document)
    admitted = decode(document)
    encoded = encode(admitted)
    # Dictionary equality alone would miss the provider's literal prompt difference.
    assert json.dumps(document, ensure_ascii=False, separators=(",", ":")) == wire
    assert json.dumps(encoded, ensure_ascii=False, separators=(",", ":")) == wire
    assert list(encoded) == list(document)
    assert document == original
    assert encode(decode(encoded)) == encoded


def test_annotation_literals_are_detached_at_both_codec_boundaries() -> None:
    annotation: dict[str, JsonValue] = {"z": [{"private": "original"}], "a": None}
    document: dict[str, JsonValue] = {"description": annotation, "type": "string", "title": None}
    original = deepcopy(document)
    admitted = decode(document)
    assert admitted.title == Annotation(None)
    annotation["z"] = []
    first = encode(admitted)
    assert first == original
    first_description = first["description"]
    assert isinstance(first_description, dict)
    first_description["z"] = ["changed output"]
    assert encode(admitted) == original
    assert admitted.keyword_order == ("description", "type", "title")


def test_absence_and_explicit_null_differ_without_changing_constraint_meaning() -> None:
    absent = decode({})
    present = decode({"type": None, "description": None})
    assert absent.types is present.types is None
    assert absent.description is None
    assert present.description == Annotation(None)
    assert encode(absent) == {}
    assert encode(present) == {"type": None, "description": None}


def test_annotations_are_literals_not_constraints_or_nested_schema_nodes() -> None:
    document: dict[str, JsonValue] = {
        "description": [{"$ref": "literal-only"}],
        "title": {"type": "integer", "enum": [1]},
        "type": "string",
    }
    admitted = decode(document)
    assert validate(Input("not an integer", admitted)).value == "not an integer"
    assert encode(admitted) == document
