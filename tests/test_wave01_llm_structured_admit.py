"""Production admission gates; only the child value-validation boundary is replaced."""

from copy import deepcopy

import pytest

from backend_logic.llm.structured.admit.contracts import (
    AdmissionResultError,
    DecodedJson,
    Input,
    ObjectOutput,
    RootShapeError,
    ValueOutput,
)
from backend_logic.llm.structured.admit.pipeline import Pipe
from backend_logic.llm.structured.admit.run import run
from backend_logic.llm.structured.schema.contracts import AdmittedSchema, Definition
from backend_logic.llm.structured.value import run as validating
from backend_logic.llm.structured.value.contracts import (
    CheckedValue,
    Property,
    ValueResultError,
    ValueValidationError,
)
from backend_logic.llm.structured.value.contracts import Input as ValidationInput
from backend_logic.storage.files import JsonValue


def test_schema_free_object_preserves_nested_response_without_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_validation(initial: ValidationInput) -> CheckedValue:
        raise AssertionError("schema-free branch called the validator")

    monkeypatch.setattr(validating, "run", unexpected_validation)
    value: dict[str, JsonValue] = {"speech": "Olá", "details": [None, True, {"count": 2}]}
    original = deepcopy(value)
    output = run(Input(DecodedJson(value), None, "object"))
    assert isinstance(output, ObjectOutput)
    assert output.value is value
    assert output.value == original
    assert output.checked_schema is None


def test_any_json_accepts_null_and_every_json_shape_without_object_promotion() -> None:
    values: tuple[JsonValue, ...] = (None, False, 0, 2.5, "", [], {})
    for value in values:
        output = run(Input(DecodedJson(value), None, "any_json"))
        assert isinstance(output, ValueOutput)
        assert output.value is value
        assert output.checked_schema is None


def test_wrong_object_root_fails_before_child_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_validation(initial: ValidationInput) -> CheckedValue:
        raise AssertionError("root rejection must precede schema validation")

    monkeypatch.setattr(validating, "run", unexpected_validation)
    schema = AdmittedSchema(Definition())
    values: tuple[JsonValue, ...] = (None, False, 1, 1.5, "private-response", [])
    for value in values:
        initial = Input(DecodedJson(value), schema, "object")
        pipe = Pipe.get(initial)
        with pytest.raises(RootShapeError, match="requires an object root"):
            pipe.require_root()
        assert pipe.container.input is initial
        assert pipe.container.root_checked is None
        assert pipe.container.schema_processed is None
        with pytest.raises(RootShapeError):
            run(initial)


def test_schema_child_receives_same_value_and_schema_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value: dict[str, JsonValue] = {"utterance": "Boa noite", "counts": [1, 3]}
    schema = AdmittedSchema(Definition(types="object", required=("utterance",)))
    calls: list[ValidationInput] = []

    def check(initial: ValidationInput) -> CheckedValue:
        assert initial.value is value
        assert initial.schema is schema
        assert initial.path == ()
        calls.append(initial)
        return CheckedValue(initial.value, initial.schema)

    monkeypatch.setattr(validating, "run", check)
    output = run(Input(DecodedJson(value), schema, "object"))
    assert isinstance(output, ObjectOutput)
    assert output.value is value
    assert output.checked_schema is schema
    assert len(calls) == 1


def test_schema_checked_null_is_not_confused_with_missing_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = AdmittedSchema(Definition(types="null"))

    def check(initial: ValidationInput) -> CheckedValue:
        assert initial.value is None
        assert initial.schema is schema
        return CheckedValue(initial.value, initial.schema)

    monkeypatch.setattr(validating, "run", check)
    output = run(Input(DecodedJson(None), schema, "any_json"))
    assert isinstance(output, ValueOutput)
    assert output.value is None
    assert output.checked_schema is schema


def test_child_content_failure_propagates_without_partial_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = AdmittedSchema(Definition(types="object"))
    initial = Input(DecodedJson({"private-key": 3}), schema, "object")
    failure = ValueValidationError("type", (Property("private-key"),))
    calls: list[ValidationInput] = []

    def reject(candidate: ValidationInput) -> CheckedValue:
        calls.append(candidate)
        raise failure

    monkeypatch.setattr(validating, "run", reject)
    pipe = Pipe.get(initial).require_root()
    with pytest.raises(ValueValidationError) as direct:
        pipe.validate_schema()
    assert direct.value is failure
    assert pipe.container.checked is None
    assert pipe.container.schema_processed is None
    with pytest.raises(ValueValidationError) as through_run:
        run(initial)
    assert through_run.value is failure
    assert len(calls) == 2
    assert "private-key" not in str(failure)


def test_child_terminal_failure_is_not_reclassified_or_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial = Input(DecodedJson({}), AdmittedSchema(Definition()), "object")
    calls: list[ValidationInput] = []

    def fail(candidate: ValidationInput) -> CheckedValue:
        calls.append(candidate)
        raise ValueResultError(candidate)

    monkeypatch.setattr(validating, "run", fail)
    with pytest.raises(ValueResultError) as failure:
        run(initial)
    assert failure.value.retryable is False
    assert failure.value.initial is calls[0]
    assert len(calls) == 1


def test_incomplete_stages_fail_explicitly() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="requires decoded response input"):
        pipe.require_root()
    with pytest.raises(RuntimeError, match="requires admitted root shape"):
        pipe.validate_schema()
    with pytest.raises(RuntimeError, match="requires admitted root shape"):
        pipe.materialize()
    pipe = Pipe.get(Input(DecodedJson({}), None, "object"))
    with pytest.raises(RuntimeError, match="requires admitted root shape"):
        pipe.materialize()
    pipe.require_root()
    with pytest.raises(RuntimeError, match="requires completed schema branch"):
        pipe.materialize()


def test_terminal_requires_matching_checked_value_and_schema() -> None:
    value: dict[str, JsonValue] = {"count": 2}
    schema = AdmittedSchema(Definition(types="object"))
    initial = Input(DecodedJson(value), schema, "object")
    pipe = Pipe.get(initial).require_root()
    pipe.container.schema_processed = True
    mismatches: tuple[CheckedValue | None, ...] = (
        None,
        CheckedValue({"count": 2}, schema),
        CheckedValue(value, AdmittedSchema(Definition(types="object"))),
    )
    for checked in mismatches:
        pipe.container.checked = checked
        with pytest.raises(RuntimeError, match="requires matching value and schema"):
            pipe.materialize()
    pipe.container.checked = CheckedValue(value, schema)
    first = pipe.materialize()
    second = pipe.materialize()
    assert first == second
    assert first.value is value
    assert second.checked_schema is schema


def test_schema_free_terminal_rejects_unrelated_validation() -> None:
    value: dict[str, JsonValue] = {}
    pipe = Pipe.get(Input(DecodedJson(value), None, "object"))
    pipe.require_root().validate_schema()
    pipe.container.checked = CheckedValue(value, AdmittedSchema(Definition()))
    with pytest.raises(RuntimeError, match="schema-free response cannot carry"):
        pipe.materialize()


def test_terminal_failure_retains_private_context_without_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value: dict[str, JsonValue] = {"private-field": "private-content"}
    schema = AdmittedSchema(Definition(types="object"))
    initial = Input(DecodedJson(value), schema, "object")
    mismatched = CheckedValue({"private-field": "private-content"}, schema)
    calls: list[ValidationInput] = []

    def inconsistent_child(candidate: ValidationInput) -> CheckedValue:
        calls.append(candidate)
        return mismatched

    monkeypatch.setattr(validating, "run", inconsistent_child)
    with pytest.raises(AdmissionResultError) as failure:
        run(initial)
    assert failure.value.initial is initial
    assert failure.value.checked is mismatched
    assert failure.value.retryable is False
    assert isinstance(failure.value.__cause__, RuntimeError)
    assert "private" not in str(failure.value)
    assert len(calls) == 1


def test_terminal_rechecks_object_shape_if_input_is_replaced_after_gate() -> None:
    pipe = Pipe.get(Input(DecodedJson({}), None, "object"))
    pipe.require_root().validate_schema()
    pipe.container.input = Input(DecodedJson(None), None, "object")
    with pytest.raises(RuntimeError, match="object root changed"):
        pipe.materialize()
