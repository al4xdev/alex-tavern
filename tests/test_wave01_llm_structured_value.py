"""Direct value.run behavior with already-admitted, stable typed schema fixtures.

Oracles come from original src/llm/schema.py:114-188, not simulated value leaves.
No schema decoder, provider, transport or original application is executed here.
"""

from copy import deepcopy
from dataclasses import dataclass

import pytest

from backend_logic.llm.structured.schema.contracts import (
    AdmittedSchema,
    ConstConstraint,
    Definition,
    EnumConstraint,
    ItemCount,
    Kind,
    TextLength,
)
from backend_logic.llm.structured.value.contracts import (
    ErrorCode,
    Index,
    Input,
    Property,
    ValueValidationError,
)
from backend_logic.llm.structured.value.pipeline import Pipe
from backend_logic.llm.structured.value.run import run
from backend_logic.storage.files import JsonValue


@dataclass(frozen=True)
class Rejection:
    value: JsonValue
    schema: Definition
    code: ErrorCode


def test_nested_run_preserves_references_and_input_values() -> None:
    label = AdmittedSchema(Definition(types="string", min_length=TextLength(1)))
    score = AdmittedSchema(Definition(types="integer", minimum=0, maximum=10))
    row = AdmittedSchema(
        Definition(
            types="object",
            properties={"label": label},
            required=("label",),
            additional=score,
        )
    )
    schema = AdmittedSchema(
        Definition(types="array", items=row, min_items=ItemCount(1), max_items=ItemCount(2))
    )
    value: JsonValue = [{"label": "á vista", "left": 0, "right": 10}]
    before = deepcopy(value)
    result = run(Input(value, schema))
    assert result.value is value
    assert result.schema is schema
    assert value == before


def test_each_type_accepts_its_values_and_rejects_other_kinds() -> None:
    accepted: list[tuple[Kind, JsonValue]] = [
        ("object", {}),
        ("array", []),
        ("string", ""),
        ("null", None),
        ("boolean", False),
        ("integer", 0),
        ("integer", -1),
        ("number", 1),
        ("number", 1.5),
    ]
    rejected: list[tuple[Kind, JsonValue]] = [
        ("object", []),
        ("array", {}),
        ("string", 1),
        ("null", False),
        ("boolean", 0),
        ("integer", True),
        ("integer", 1.0),
        ("number", False),
        ("number", "1"),
    ]
    for kind, value in accepted:
        assert run(Input(value, AdmittedSchema(Definition(types=kind)))).value is value
    for kind, value in rejected:
        with pytest.raises(ValueValidationError) as failure:
            run(Input(value, AdmittedSchema(Definition(types=kind))))
        assert failure.value.code == "type"


def test_union_absent_type_and_nullable_const() -> None:
    nullable = AdmittedSchema(Definition(types=("string", "null")))
    assert run(Input(None, nullable)).value is None
    assert run(Input("", nullable)).value == ""
    with pytest.raises(ValueValidationError, match="^type$"):
        run(Input(0, nullable))
    schema = AdmittedSchema(Definition(const=ConstConstraint(None)))
    assert run(Input(None, schema)).schema is schema
    with pytest.raises(ValueValidationError, match="^const$"):
        run(Input(False, schema))
    unconstrained = AdmittedSchema(Definition())
    values: list[JsonValue] = [None, True, 1, 1.0, "", [], {}]
    for value in values:
        assert run(Input(value, unconstrained)).value is value


def test_literal_equality_keeps_source_python_semantics() -> None:
    # Bool/numeric separation remains a proposal, not adopted behavior.
    pairs: list[tuple[JsonValue, JsonValue]] = [
        (True, 1),
        (False, 0),
        (1, 1.0),
        ([True, {"flag": False}], [1, {"flag": 0}]),
        ({"a": [True], "b": 2}, {"b": 2.0, "a": [1.0]}),
    ]
    for value, literal in pairs:
        schema = AdmittedSchema(
            Definition(enum=EnumConstraint((literal, literal)), const=ConstConstraint(literal))
        )
        assert run(Input(value, schema)).value is value
    for constraint in (Definition(enum=EnumConstraint(())), Definition(enum=EnumConstraint((2,)))):
        with pytest.raises(ValueValidationError, match="^enum$"):
            run(Input(1, AdmittedSchema(constraint)))
    with pytest.raises(ValueValidationError, match="^const$"):
        run(Input([1, 2], AdmittedSchema(Definition(const=ConstConstraint([2, 1])))))


def test_local_constraints_reject_with_safe_codes_and_private_paths() -> None:
    cases = [
        Rejection("á", Definition(min_length=TextLength(2)), "string_length"),
        Rejection("abc", Definition(max_length=TextLength(2)), "string_length"),
        Rejection("other", Definition(pattern="secret-pattern"), "pattern"),
        Rejection(1, Definition(minimum=2), "number_bounds"),
        Rejection(2.5, Definition(maximum=2), "number_bounds"),
        Rejection({}, Definition(required=("secret-required",)), "required"),
        Rejection([], Definition(min_items=ItemCount(1)), "array_length"),
        Rejection([1, 2], Definition(max_items=ItemCount(1)), "array_length"),
    ]
    path = (Property("private-root"), Index(3))
    for case in cases:
        initial = Input(case.value, AdmittedSchema(case.schema), path)
        pipe = Pipe.get(initial)
        with pytest.raises(ValueValidationError) as failure:
            pipe.check_local()
        assert failure.value.code == case.code
        assert str(failure.value) == case.code
        assert failure.value.path == path
        assert "private-root" not in repr(failure.value)
        assert pipe.container.local_checked is None
        assert pipe.container.input is initial
        assert pipe.container.children is None


def test_constraints_apply_only_to_relevant_value_kind() -> None:
    schema = AdmittedSchema(
        Definition(
            min_length=TextLength(2),
            max_length=TextLength(2),
            pattern="á",
            minimum=2,
            maximum=2,
            required=("present",),
            min_items=ItemCount(2),
            max_items=ItemCount(2),
        )
    )
    values: list[JsonValue] = [None, True, "xá", 2, 2.0, {"present": None}, [None, None]]
    for value in values:
        assert run(Input(value, schema)).value is value
    # Pattern uses search, not fullmatch; string length counts Unicode characters.
    assert run(Input("á", AdmittedSchema(Definition(max_length=TextLength(1))))).value == "á"


def test_child_selection_uses_input_order_property_precedence_and_exact_paths() -> None:
    explicit = AdmittedSchema(Definition(types="string"))
    additional = AdmittedSchema(Definition(types="integer"))
    schema = AdmittedSchema(
        Definition(properties={"second": explicit, "missing": explicit}, additional=additional)
    )
    value: dict[str, JsonValue] = {"first": 1, "second": "two", "third": 3}
    initial = Input(value, schema, (Index(2),))
    pipe = Pipe.get(initial).check_local().select_children()
    children = pipe.container.children
    assert children is not None
    inputs = tuple(child for child in children if isinstance(child, Input))
    assert len(inputs) == len(children)
    assert tuple(child.path for child in children) == (
        (Index(2), Property("first")),
        (Index(2), Property("second")),
        (Index(2), Property("third")),
    )
    assert tuple(child.schema for child in inputs) == (additional, explicit, additional)
    assert tuple(child.value for child in inputs) == (1, "two", 3)
    assert pipe.validate_children().materialize().value is value
    assert "missing" not in value


def test_additional_properties_and_arrays_without_items_are_unconstrained() -> None:
    for additional in (None, True):
        schema = AdmittedSchema(Definition(additional=additional))
        pipe = Pipe.get(Input({"extra": [None, "text"]}, schema)).check_local().select_children()
        assert pipe.container.children == ()
        pipe.validate_children().materialize()
    pipe = Pipe.get(Input([None, "text"], AdmittedSchema(Definition()))).check_local()
    assert pipe.select_children().container.children == ()
    explicit = AdmittedSchema(Definition())
    schema = AdmittedSchema(Definition(properties={"allowed": explicit}, additional=False))
    assert run(Input({"allowed": None}, schema)).schema is schema
    with pytest.raises(ValueValidationError) as failure:
        run(Input({"private-extra": None}, schema, (Index(4),)))
    assert failure.value.code == "additional_property"
    assert failure.value.path == (Index(4), Property("private-extra"))
    assert str(failure.value) == "additional_property"


def test_recursive_error_retains_full_path_and_first_child_failure() -> None:
    integer = AdmittedSchema(Definition(types="integer"))
    array = AdmittedSchema(Definition(items=integer))
    schema = AdmittedSchema(Definition(properties={"private-list": array}, additional=integer))
    initial = Input({"private-list": [1, "invalid"], "later": False}, schema)
    pipe = Pipe.get(initial).check_local().select_children()
    with pytest.raises(ValueValidationError) as failure:
        pipe.validate_children()
    assert failure.value.code == "type"
    assert failure.value.path == (Property("private-list"), Index(1))
    assert pipe.container.children_checked is None
    with pytest.raises(RuntimeError, match="complete validation"):
        pipe.materialize()


@pytest.mark.parametrize("case", ["invalid_first", "forbidden_first", "valid_first"])
def test_selection_preserves_source_interleaved_failure_precedence(case: str) -> None:
    # Source schema.py:169-176 traverses object values in insertion order.
    integer = AdmittedSchema(Definition(types="integer"))
    schema = AdmittedSchema(Definition(properties={"first": integer}, additional=False))
    value: dict[str, JsonValue] = {"first": "invalid", "later-forbidden": None}
    if case == "forbidden_first":
        value = {"later-forbidden": None, "first": "invalid"}
    elif case == "valid_first":
        value["first"] = 1
    initial = Input(value, schema)
    pipe = Pipe.get(initial).check_local().select_children()
    assert pipe.container.children is not None and len(pipe.container.children) == 2
    with pytest.raises(ValueValidationError) as failure:
        pipe.validate_children()
    assert failure.value.code == ("type" if case == "invalid_first" else "additional_property")
    assert failure.value.path == (
        Property("first" if case == "invalid_first" else "later-forbidden"),
    )
    assert pipe.container.children_checked is None


def test_empty_constraints_and_exact_zero_lengths() -> None:
    schema = AdmittedSchema(
        Definition(
            properties={},
            required=(),
            min_items=ItemCount(0),
            max_items=ItemCount(0),
            min_length=TextLength(0),
            max_length=TextLength(0),
            pattern="",
            minimum=0,
            maximum=0,
        )
    )
    values: list[JsonValue] = [[], {}, "", 0, 0.0]
    for value in values:
        assert run(Input(value, schema)).value is value
    with pytest.raises(ValueValidationError, match="^array_length$"):
        run(Input([None], schema))
    with pytest.raises(ValueValidationError, match="^string_length$"):
        run(Input("x", schema))


def test_incomplete_stages_fail_explicitly_and_success_materializes_without_rechecking() -> None:
    pipe = Pipe()
    assert pipe.container.input is None
    with pytest.raises(RuntimeError, match="requires input"):
        pipe.check_local()
    with pytest.raises(RuntimeError, match="local admission"):
        pipe.select_children()
    with pytest.raises(RuntimeError, match="local admission"):
        pipe.validate_children()
    with pytest.raises(RuntimeError, match="complete validation"):
        pipe.materialize()
    initial = Input(None, AdmittedSchema(Definition(types="null")))
    pipe = Pipe.get(initial)
    with pytest.raises(RuntimeError, match="local admission"):
        pipe.select_children()
    pipe.check_local()
    with pytest.raises(RuntimeError, match="complete validation"):
        pipe.materialize()
    pipe.select_children()
    with pytest.raises(RuntimeError, match="complete validation"):
        pipe.materialize()
    pipe.validate_children()
    assert pipe.materialize().value is None
    assert pipe.materialize().schema is initial.schema
    assert Pipe.get(initial).container.local_checked is None
