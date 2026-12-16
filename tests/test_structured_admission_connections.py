"""Decoded JSON -> actual schema/value/admission runs, with finite typed leaves."""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Literal, Self

import pytest
from test_schema_definition_connections import SimulatedDecode
from test_schema_definition_connections import prepare as prepare_schema

from backend_logic.llm.structured.admit.container import Container as AdmitContainer
from backend_logic.llm.structured.admit.contracts import (
    AdmissionResultError,
    DecodedJson,
    ObjectOutput,
    Output,
    RootShapeError,
    ValueOutput,
)
from backend_logic.llm.structured.admit.contracts import (
    Input as AdmitInput,
)
from backend_logic.llm.structured.admit.pipeline import Pipe as Admit
from backend_logic.llm.structured.admit.run import run as admit
from backend_logic.llm.structured.schema.contracts import AdmittedSchema
from backend_logic.llm.structured.schema.decode.pipeline import Pipe as SchemaDecode
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.structured.value.container import Container as ValueContainer
from backend_logic.llm.structured.value.container import ForbiddenProperty
from backend_logic.llm.structured.value.contracts import (
    CheckedValue,
    ErrorCode,
    Index,
    Path,
    Property,
    ValueResultError,
    ValueValidationError,
)
from backend_logic.llm.structured.value.contracts import (
    Input as ValueInput,
)
from backend_logic.llm.structured.value.pipeline import Pipe as Value
from backend_logic.storage.files import JsonValue

type Case = Literal[
    "nested",
    "no_schema",
    "null_value",
    "wrong_root",
    "missing_required",
    "extra_property",
    "additional_schema",
    "bool_integer",
    "float_integer",
    "bounds",
    "array_length",
    "enum_bool_source",
    "numeric_enum",
    "const",
    "empty_enum",
    "text",
    "text_length",
    "text_pattern",
    "value_result_failure",
    "admit_result_failure",
]
type Event = tuple[Literal["local", "select", "checked"], Path]


@dataclass
class Frame:
    initial: ValueInput
    children: tuple[ValueInput, ...] = ()
    local_error: ErrorCode | None = None
    extra_error: bool = False


@dataclass
class ValueSimulation(ValueContainer):
    frames: list[Frame] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    frame: Frame | None = None
    fail_result: bool = False


class SimulatedValue(Value):
    def __init__(self) -> None:
        self.container: ValueSimulation = ValueSimulation()

    def check_local(self) -> Self:
        initial = self.container.input
        assert initial is not None
        for frame in self.container.frames:
            if frame.initial.path == initial.path:
                assert initial.value is frame.initial.value
                assert initial.schema is frame.initial.schema
                self.container.frame = frame
                self.container.events.append(("local", initial.path))
                if frame.local_error is not None:
                    raise ValueValidationError(frame.local_error, initial.path)
                self.container.local_checked = True
                return self
        raise AssertionError("unregistered finite value fixture")

    def select_children(self) -> Self:
        assert self.container.local_checked is True
        frame = self.container.frame
        assert frame is not None
        self.container.events.append(("select", frame.initial.path))
        self.container.children = frame.children
        if frame.extra_error:
            self.container.children += (
                ForbiddenProperty(frame.initial.path + (Property("private-extra"),)),
            )
        return self

    def materialize(self) -> CheckedValue:
        assert self.container.children_checked is True
        initial = self.container.input
        assert initial is not None
        if self.container.fail_result and not initial.path:
            raise RuntimeError("synthetic value result failure")
        self.container.events.append(("checked", initial.path))
        return CheckedValue(initial.value, initial.schema)


@dataclass
class AdmitSimulation(AdmitContainer):
    fail_result: bool = False


class SimulatedAdmit(Admit):
    def __init__(self) -> None:
        self.container: AdmitSimulation = AdmitSimulation()

    def require_root(self) -> Self:
        initial = self.container.input
        assert initial is not None
        if initial.root == "object" and not isinstance(initial.decoded.value, dict):
            raise RootShapeError()
        self.container.root_checked = True
        return self

    def materialize(self) -> Output:
        initial = self.container.input
        assert initial is not None and self.container.schema_processed is True
        if initial.schema is not None:
            assert self.container.checked is not None
            assert self.container.checked.value is initial.decoded.value
            assert self.container.checked.schema is initial.schema
        else:
            assert self.container.checked is None
        if self.container.fail_result:
            raise RuntimeError("synthetic admission result failure")
        if initial.root == "object":
            assert isinstance(initial.decoded.value, dict)
            return ObjectOutput(initial.decoded.value, initial.schema)
        return ValueOutput(initial.decoded.value, initial.schema)


def value_fixture(case: Case, schema: AdmittedSchema) -> tuple[JsonValue, list[Frame]]:
    if case in {"null_value", "wrong_root", "text", "text_length", "text_pattern"}:
        scalar: JsonValue = None
        error: ErrorCode | None = None
        if case == "text":
            scalar = "á vista"
        elif case == "text_length":
            scalar, error = "á12345678", "string_length"
        elif case == "text_pattern":
            scalar, error = "outra", "pattern"
        return scalar, [Frame(ValueInput(scalar, schema), local_error=error)]
    if case == "empty_enum":
        empty: dict[str, JsonValue] = {}
        return empty, [Frame(ValueInput(empty, schema), local_error="enum")]
    if case == "additional_schema":
        extras: dict[str, JsonValue] = {"left": 2, "right": 3}
        assert schema.additional is not None and not isinstance(schema.additional, bool)
        extra_inputs = tuple(
            ValueInput(value, schema.additional, (Property(key),)) for key, value in extras.items()
        )
        return extras, [
            Frame(ValueInput(extras, schema), extra_inputs),
            *(Frame(child) for child in extra_inputs),
        ]
    counts: list[JsonValue] = [1, 2]
    labels: list[JsonValue] = ["a", 1, True, None]
    body: dict[str, JsonValue] = {"caption": None, "counts": counts, "literal": {"labels": labels}}
    if case == "no_schema":
        return {"not-schema-checked": [False, "livre"]}, []
    if case == "missing_required":
        body.pop("counts")
        return body, [Frame(ValueInput(body, schema), local_error="required")]
    if case == "extra_property":
        body["private-extra"] = "fixture-private-value"
    if case == "bool_integer":
        counts[0] = True
    elif case == "float_integer":
        counts[0] = 1.0
    elif case == "bounds":
        counts[1] = 10
    elif case == "array_length":
        counts.append(3)
    elif case == "enum_bool_source":
        labels[1] = True
    elif case == "numeric_enum":
        labels[1] = 1.0
    elif case == "const":
        body["caption"] = "á"
    assert schema.properties is not None
    caption = ValueInput(body["caption"], schema.properties["caption"], (Property("caption"),))
    array = ValueInput(counts, schema.properties["counts"], (Property("counts"),))
    literal = ValueInput(body["literal"], schema.properties["literal"], (Property("literal"),))
    assert array.schema.items is not None
    items = tuple(
        ValueInput(value, array.schema.items, array.path + (Index(index),))
        for index, value in enumerate(counts)
    )
    frames = [
        Frame(
            ValueInput(body, schema),
            (caption, array, literal),
            extra_error=case == "extra_property",
        ),
        Frame(caption, local_error="const" if case == "const" else None),
        Frame(array, items, local_error="array_length" if case == "array_length" else None),
        Frame(literal),
    ]
    for index, child in enumerate(items):
        local_error: ErrorCode | None = None
        if index == 0 and case in {"bool_integer", "float_integer"}:
            local_error = "type"
        elif index == 1 and case == "bounds":
            local_error = "number_bounds"
        frames.append(Frame(child, local_error=local_error))
    return body, frames


@pytest.mark.parametrize(
    "case",
    [
        "nested",
        "no_schema",
        "null_value",
        "wrong_root",
        "missing_required",
        "extra_property",
        "additional_schema",
        "bool_integer",
        "float_integer",
        "bounds",
        "array_length",
        "enum_bool_source",
        "numeric_enum",
        "const",
        "empty_enum",
        "text",
        "text_length",
        "text_pattern",
        "value_result_failure",
        "admit_result_failure",
    ],
)
def test_schema_definition_to_decoded_response_and_recursive_value_admission(
    case: Case,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if case in {"null_value", "wrong_root", "text", "text_length", "text_pattern"}:
        schema_frame, schema_frames = prepare_schema("nullable")
        if case in {"text", "text_length", "text_pattern"}:
            # Alter the finite external/typed fixture BEFORE actual schema admission.
            schema_frame.local.const = None
            schema_frame.wire.pop("const")
    elif case == "additional_schema":
        schema_frame, schema_frames = prepare_schema("additional")
    elif case == "empty_enum":
        schema_frame, schema_frames = prepare_schema("empty_fields")
    else:
        schema_frame, schema_frames = prepare_schema("nested")

    def schema_factory(initial: JsonValue) -> SchemaDecode:
        pipe = SimulatedDecode()
        pipe.container.input, pipe.container.frames = initial, schema_frames
        return pipe

    monkeypatch.setattr(SchemaDecode, "get", staticmethod(schema_factory))
    schema = decode_schema(schema_frame.document)
    body, frames = value_fixture(case, schema)
    original_body, original_schema = deepcopy(body), deepcopy(schema)
    events: list[Event] = []
    value_pipes: list[SimulatedValue] = []
    parent = SimulatedAdmit()
    parent.container.fail_result = case == "admit_result_failure"

    def value_factory(initial: ValueInput) -> Value:
        pipe = SimulatedValue()
        pipe.container.input, pipe.container.frames, pipe.container.events = initial, frames, events
        pipe.container.fail_result = case == "value_result_failure"
        value_pipes.append(pipe)
        return pipe

    def admit_factory(initial: AdmitInput) -> Admit:
        parent.container.input = initial
        return parent

    monkeypatch.setattr(Value, "get", staticmethod(value_factory))
    monkeypatch.setattr(Admit, "get", staticmethod(admit_factory))
    requested_root: Literal["object", "any_json"] = (
        "any_json" if case in {"null_value", "text", "text_length", "text_pattern"} else "object"
    )
    initial = AdmitInput(DecodedJson(body), None if case == "no_schema" else schema, requested_root)
    if case == "wrong_root":
        with pytest.raises(RootShapeError):
            admit(initial)
        assert not events and not value_pipes
        assert parent.container.schema_processed is None
    elif case in {
        "missing_required",
        "extra_property",
        "bool_integer",
        "float_integer",
        "bounds",
        "array_length",
        "const",
        "empty_enum",
        "text_length",
        "text_pattern",
    }:
        with pytest.raises(ValueValidationError) as failure:
            admit(initial)
        expected_codes: dict[str, ErrorCode] = {
            "missing_required": "required",
            "extra_property": "additional_property",
            "bool_integer": "type",
            "float_integer": "type",
            "bounds": "number_bounds",
            "array_length": "array_length",
            "const": "const",
            "empty_enum": "enum",
            "text_length": "string_length",
            "text_pattern": "pattern",
        }
        assert failure.value.code == expected_codes[case]
        assert "fixture-private-value" not in str(failure.value)
        assert "private-extra" not in str(failure.value)
        assert ("checked", ()) not in events
        assert parent.container.checked is None and parent.container.schema_processed is None
        if case in {"bool_integer", "float_integer", "bounds"}:
            assert failure.value.path == (Property("counts"), Index(1 if case == "bounds" else 0))
            assert ("local", (Property("literal"),)) not in events
    elif case == "value_result_failure":
        with pytest.raises(ValueResultError) as terminal:
            admit(initial)
        assert terminal.value.initial.value is body and terminal.value.retryable is False
        assert value_pipes[0].container.children_checked is True
        assert parent.container.checked is None and parent.container.schema_processed is None
    elif case == "admit_result_failure":
        with pytest.raises(AdmissionResultError) as admission_failure:
            admit(initial)
        assert (
            admission_failure.value.initial is initial
            and admission_failure.value.retryable is False
        )
        assert admission_failure.value.checked is parent.container.checked
        assert parent.container.schema_processed is True
        assert events.count(("checked", ())) == 1
    else:
        output = admit(initial)
        assert output.value is body
        assert output.checked_schema is initial.schema
        assert parent.container.schema_processed is True
        assert isinstance(output, ObjectOutput if requested_root == "object" else ValueOutput)
        if case == "no_schema":
            assert not events and parent.container.checked is None
        else:
            assert parent.container.checked is not None
            assert events[-1] == ("checked", ())
            assert events.count(("local", ())) == 1
            if case in {"nested", "numeric_enum"}:
                assert (
                    events.index(("checked", (Property("counts"), Index(1))))
                    < events.index(("checked", (Property("counts"),)))
                    < events.index(("checked", ()))
                )
    assert body == original_body and schema == original_schema
