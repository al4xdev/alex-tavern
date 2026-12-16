"""Finite local leaves around actual recursive definition and codec compositions."""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Literal, Self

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
    SchemaDocument,
    TextLength,
)
from backend_logic.llm.structured.schema.decode.container import ChildDefinition, Children
from backend_logic.llm.structured.schema.decode.container import Container as DecodeContainer
from backend_logic.llm.structured.schema.decode.pipeline import Pipe as Decode
from backend_logic.llm.structured.schema.decode.run import run as decode
from backend_logic.llm.structured.schema.encode.container import Container as EncodeContainer
from backend_logic.llm.structured.schema.encode.pipeline import Pipe as Encode
from backend_logic.llm.structured.schema.encode.run import run as encode
from backend_logic.storage.files import JsonValue

type Case = Literal[
    "nested",
    "shared",
    "empty",
    "invalid_root",
    "empty_fields",
    "additional",
    "nullable",
    "null_constraint",
    "unsupported",
    "invalid_union",
    "bad_pattern",
    "bad_bounds",
    "cycle",
    "encode_child_failure",
    "decode_result_failure",
    "encode_result_failure",
]
type Event = tuple[Literal["read", "admitted", "emit", "encoded", "cycle"], str]


@dataclass
class Frame:
    name: str
    document: JsonValue
    local: Definition
    wire: dict[str, JsonValue]
    children: Children = field(default_factory=Children)
    error: ErrorCode | None = None


@dataclass
class DecodeSimulation(DecodeContainer):
    frames: list[Frame] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    name: str = ""
    fail_result: bool = False


class SimulatedDecode(Decode):
    def __init__(self) -> None:
        self.container: DecodeSimulation = DecodeSimulation()

    def read_local(self, *, ancestors: frozenset[DefinitionIdentity]) -> Self:
        identity = DefinitionIdentity(id(self.container.input))
        if identity in ancestors:
            self.container.events.append(("cycle", "ancestor"))
            raise DefinitionError("cyclic_definition")
        for frame in self.container.frames:
            if self.container.input is frame.document:
                self.container.name = frame.name
                self.container.events.append(("read", frame.name))
                if frame.error is not None:
                    raise DefinitionError(frame.error)
                self.container.draft = deepcopy(frame.local)
                self.container.children = frame.children
                self.container.lineage = ancestors | {identity}
                return self
        raise AssertionError("unregistered finite definition fixture")

    def materialize(self) -> AdmittedSchema:
        assert self.container.draft is not None
        assert self.container.children_decoded is True
        if self.container.fail_result and self.container.name == "root":
            raise RuntimeError("synthetic definition result failure")
        self.container.events.append(("admitted", self.container.name))
        return AdmittedSchema(self.container.draft)


@dataclass
class EncodeSimulation(EncodeContainer):
    frames: list[Frame] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    name: str = ""
    fail_child: bool = False
    fail_result: bool = False


class SimulatedEncode(Encode):
    def __init__(self) -> None:
        self.container: EncodeSimulation = EncodeSimulation()

    def emit_local(self) -> Self:
        assert self.container.input is not None
        local = deepcopy(self.container.input)
        local.properties = None
        local.items = None
        if not isinstance(local.additional, bool):
            local.additional = None
        for frame in self.container.frames:
            if local == frame.local:
                self.container.name = frame.name
                self.container.events.append(("emit", frame.name))
                if self.container.fail_child and frame.name == "count":
                    raise RuntimeError("synthetic child encoding failure")
                # Only local wire fields: actual child runs must supply every subtree.
                self.container.document = deepcopy(frame.wire)
                return self
        raise AssertionError("unregistered finite encoding fixture")

    def materialize(self) -> SchemaDocument:
        assert self.container.document is not None and self.container.children_encoded is True
        if self.container.fail_result and self.container.name == "root":
            raise RuntimeError("synthetic encoding result failure")
        self.container.events.append(("encoded", self.container.name))
        return SchemaDocument(self.container.document)


def prepare(case: Case) -> tuple[Frame, list[Frame]]:
    text_wire: dict[str, JsonValue] = {
        "type": ["string", "null"],
        "const": None,
        "minLength": 0,
        "maxLength": 8,
        "pattern": "^á",
        "title": "Texto",
        "description": "Vista pública",
    }
    text = Frame(
        "text",
        text_wire,
        Definition(
            types=("string", "null"),
            const=ConstConstraint(None),
            min_length=TextLength(0),
            max_length=TextLength(8),
            pattern="^á",
            title=Annotation("Texto"),
            description=Annotation("Vista pública"),
        ),
        text_wire,
    )
    count_wire: dict[str, JsonValue] = {"type": "integer", "minimum": 0, "maximum": 9}
    count = Frame(
        "count", count_wire, Definition(types="integer", minimum=0, maximum=9), count_wire
    )
    array_wire: dict[str, JsonValue] = {"type": "array", "minItems": 0, "maxItems": 2}
    array = Frame(
        "array",
        {**array_wire, "items": count.document},
        Definition(
            types="array",
            min_items=ItemCount(0),
            max_items=ItemCount(2),
        ),
        array_wire,
        Children(items=ChildDefinition(count.document)),
    )
    literal: JsonValue = {"labels": ["a", 1, True, None]}
    literal_wire: dict[str, JsonValue] = {"enum": [literal]}
    enumeration = Frame(
        "literal", literal_wire, Definition(enum=EnumConstraint((literal,))), literal_wire
    )
    frames = [text, count, array, enumeration]
    root_wire: dict[str, JsonValue] = {
        "type": "object",
        "required": ["caption", "counts"],
        "additionalProperties": False,
        "title": "Observações",
    }
    properties: dict[str, JsonValue] = {
        "caption": text.document,
        "counts": array.document,
        "literal": enumeration.document,
    }
    root = Frame(
        "root",
        {**root_wire, "properties": properties},
        Definition(
            types="object",
            required=("caption", "counts"),
            additional=False,
            title=Annotation("Observações"),
        ),
        root_wire,
        Children(properties=properties),
    )
    if case == "shared":
        shared: dict[str, JsonValue] = {"a": text.document, "b": text.document}
        root = Frame(
            "root",
            {"type": "object", "properties": shared},
            Definition(types="object"),
            {"type": "object"},
            Children(properties=shared),
        )
    elif case == "empty":
        root = Frame("root", {}, Definition(), {})
    elif case == "invalid_root":
        root = Frame("root", None, Definition(), {}, error="invalid_definition")
    elif case == "empty_fields":
        wire: dict[str, JsonValue] = {
            "type": ["object"],
            "enum": [],
            "required": [],
            "additionalProperties": True,
        }
        root = Frame(
            "root",
            {**wire, "properties": {}},
            Definition(
                types=("object",),
                enum=EnumConstraint(()),
                required=(),
                additional=True,
            ),
            wire,
            Children(properties={}),
        )
    elif case == "additional":
        root = Frame(
            "root",
            {"type": "object", "additionalProperties": count.document},
            Definition(types="object"),
            {"type": "object"},
            Children(additional=ChildDefinition(count.document)),
        )
    elif case == "nullable":
        return text, frames
    elif case == "null_constraint":
        root = Frame("root", {"type": None, "minLength": None}, Definition(), {})
    elif case in {"unsupported", "invalid_union", "bad_pattern", "bad_bounds"}:
        malformed: dict[str, JsonValue]
        error: ErrorCode
        if case == "unsupported":
            malformed, error = {"oneOf": []}, "unsupported_keyword"
        elif case == "invalid_union":
            malformed, error = {"type": []}, "invalid_type"
        elif case == "bad_pattern":
            malformed, error = {"pattern": "["}, "invalid_pattern"
        else:
            malformed, error = {"minimum": 5, "maximum": 4}, "invalid_constraint"
        frames.append(Frame("bad", malformed, Definition(), {}, error=error))
        # Earlier sibling completes; failure prevents later sibling/parent admission.
        properties["counts"] = malformed
    elif case == "cycle":
        cycle: dict[str, JsonValue] = {"type": "object"}
        cyclic_properties: dict[str, JsonValue] = {"self": cycle}
        cycle["properties"] = cyclic_properties
        root = Frame(
            "root",
            cycle,
            Definition(types="object"),
            {"type": "object"},
            Children(properties=cyclic_properties),
        )
    frames.append(root)
    return root, frames


@pytest.mark.parametrize(
    "case",
    [
        "nested",
        "shared",
        "empty",
        "invalid_root",
        "empty_fields",
        "additional",
        "nullable",
        "null_constraint",
        "unsupported",
        "invalid_union",
        "bad_pattern",
        "bad_bounds",
        "cycle",
        "encode_child_failure",
        "decode_result_failure",
        "encode_result_failure",
    ],
)
def test_recursive_definition_admission_and_boundary_codec(
    case: Case,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, frames = prepare(case)
    events: list[Event] = []
    decoders: list[SimulatedDecode] = []
    encoders: list[SimulatedEncode] = []

    def decode_factory(initial: JsonValue) -> Decode:
        pipe = SimulatedDecode()
        pipe.container.input, pipe.container.frames, pipe.container.events = initial, frames, events
        pipe.container.fail_result = case == "decode_result_failure"
        decoders.append(pipe)
        return pipe

    def encode_factory(initial: AdmittedSchema) -> Encode:
        pipe = SimulatedEncode()
        pipe.container.input, pipe.container.frames, pipe.container.events = initial, frames, events
        pipe.container.fail_child = case == "encode_child_failure"
        pipe.container.fail_result = case == "encode_result_failure"
        encoders.append(pipe)
        return pipe

    monkeypatch.setattr(Decode, "get", staticmethod(decode_factory))
    monkeypatch.setattr(Encode, "get", staticmethod(encode_factory))
    if case in {
        "unsupported",
        "invalid_union",
        "bad_pattern",
        "bad_bounds",
        "cycle",
        "invalid_root",
    }:
        with pytest.raises(DefinitionError) as failure:
            decode(root.document)
        assert (
            failure.value.code
            == {
                "unsupported": "unsupported_keyword",
                "invalid_union": "invalid_type",
                "bad_pattern": "invalid_pattern",
                "bad_bounds": "invalid_constraint",
                "cycle": "cyclic_definition",
                "invalid_root": "invalid_definition",
            }[case]
        )
        assert decoders[0].container.children_decoded is None
        assert ("admitted", "root") not in events
        assert not encoders
        if case == "cycle":
            assert events == [("read", "root"), ("cycle", "ancestor")]
        elif case == "invalid_root":
            assert events == [("read", "root")]
        else:
            assert events == [
                ("read", "root"),
                ("read", "text"),
                ("admitted", "text"),
                ("read", "bad"),
            ]
        return
    original = deepcopy(root.document)
    if case == "decode_result_failure":
        with pytest.raises(RuntimeError, match="definition result failure"):
            decode(root.document)
        assert decoders[0].container.children_decoded is True
        assert not encoders
        return
    admitted = decode(root.document)
    canonical = deepcopy(admitted)
    if case in {"encode_child_failure", "encode_result_failure"}:
        with pytest.raises(RuntimeError, match="encoding failure|encoding result failure"):
            encode(admitted)
        assert ("encoded", "root") not in events
        assert encoders[0].container.children_encoded is (
            True if case == "encode_result_failure" else None
        )
    else:
        document = encode(admitted)
        assert document == ({} if case == "null_constraint" else root.document)
        assert document is not root.document
        if case == "nested":
            assert admitted.properties is not None
            assert admitted.properties["caption"].const == ConstConstraint(None)
            assert admitted.properties["counts"].items is not None
            assert admitted.properties["counts"].items.maximum == 9
            assert admitted.properties["counts"].min_items == ItemCount(0)
            wire_properties = document["properties"]
            assert isinstance(wire_properties, dict)
            wire_literal = wire_properties["literal"]
            assert isinstance(wire_literal, dict)
            wire_enum = wire_literal["enum"]
            assert isinstance(wire_enum, list)
            wire_enum.append("changed boundary literal")
            assert (
                events.index(("admitted", "count"))
                < events.index(("admitted", "array"))
                < events.index(("admitted", "root"))
            )
            assert (
                events.index(("encoded", "count"))
                < events.index(("encoded", "array"))
                < events.index(("encoded", "root"))
            )
        elif case == "shared":
            assert admitted.properties is not None
            assert admitted.properties["a"] == admitted.properties["b"]
            assert admitted.properties["a"] is not admitted.properties["b"]
            assert events.count(("admitted", "text")) == 2
    assert admitted == canonical
    assert root.document == original
