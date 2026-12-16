"""Source-derived application policy cases, executing production code without mocks."""

from copy import deepcopy

import pytest

from backend_logic.runtime.config.application.contracts import Field, SettingsError
from backend_logic.runtime.config.application.pipeline import Pipe
from backend_logic.runtime.config.application.run import run
from backend_logic.storage.files import JsonValue


def required_document() -> dict[str, JsonValue]:
    return {
        "schema_version": 2,
        "compaction_keep_recent_turns": 200,
        "automatic_compaction_enabled": False,
        "automatic_compaction_threshold_percent": 80,
    }


def test_required_only_document_uses_current_schema_optional_defaults() -> None:
    document = required_document()
    before = deepcopy(document)
    actual = run(document)
    assert document == before
    assert actual.language == ""
    assert actual.compaction.keep_recent_turns == 200
    assert actual.compaction.automatic_enabled is False
    assert actual.compaction.threshold_percent == 80
    assert actual.auto_events.enabled is True
    assert actual.auto_events.base_probability == 0.05
    assert actual.auto_events.growth_per_quiet_turn == 0.12
    assert actual.auto_events.max_probability == 0.85
    assert actual.autonomous_burst_max_beats == 6
    assert actual.direction.roteiro_enabled is False
    assert actual.direction.character_alignment_enabled is False


def test_explicit_values_preserve_independent_probabilities_and_direction() -> None:
    document = required_document()
    document.update(
        {
            "language": " \tPortuguês\n",
            "compaction_keep_recent_turns": 10**100,
            "automatic_compaction_enabled": True,
            "automatic_compaction_threshold_percent": 100,
            "auto_event_enabled": False,
            "auto_event_base_probability": 0.9,
            "auto_event_growth_per_quiet_turn": 0.3,
            "auto_event_max_probability": 0.4,
            "autonomous_burst_max_beats": 24,
            "roteiro_enabled": False,
            "character_roteiro_alignment_enabled": True,
            # Provider validation belongs to the parent, not this application slice.
            "providers": "not admitted here",
        }
    )
    before = deepcopy(document)
    actual = run(document)
    assert actual.language == "Português"
    assert actual.compaction.keep_recent_turns == 10**100
    assert actual.compaction.automatic_enabled is True
    assert actual.compaction.threshold_percent == 100
    assert actual.auto_events.enabled is False
    assert actual.auto_events.base_probability == 0.9
    assert actual.auto_events.growth_per_quiet_turn == 0.3
    assert actual.auto_events.max_probability == 0.4
    assert actual.autonomous_burst_max_beats == 24
    assert actual.direction.roteiro_enabled is False
    assert actual.direction.character_alignment_enabled is True
    assert document == before


def test_inclusive_numeric_boundaries_and_empty_language() -> None:
    for threshold, limit, probability in [(1, 1, 0), (100, 24, 1)]:
        document = required_document()
        document.update(
            {
                "language": " \t\n",
                "compaction_keep_recent_turns": 1,
                "automatic_compaction_threshold_percent": threshold,
                "autonomous_burst_max_beats": limit,
                "auto_event_base_probability": probability,
                "auto_event_growth_per_quiet_turn": probability,
                "auto_event_max_probability": probability,
            }
        )
        actual = run(document)
        assert actual.language == ""
        assert actual.compaction.keep_recent_turns == 1
        assert actual.compaction.threshold_percent == threshold
        assert actual.autonomous_burst_max_beats == limit
        assert actual.auto_events.base_probability == float(probability)
        assert actual.auto_events.growth_per_quiet_turn == float(probability)
        assert actual.auto_events.max_probability == float(probability)
        assert isinstance(actual.auto_events.base_probability, float)


@pytest.mark.parametrize("value", [None, False, 2, 2.0, "private-invalid-input", []])
def test_nonobject_root_is_rejected_without_echoing_input(value: JsonValue) -> None:
    with pytest.raises(SettingsError) as error:
        run(value)
    assert error.value.field is None
    assert str(error.value) == "Invalid application settings"


@pytest.mark.parametrize("value", [None, True, False, 1, 3, 2.0, "2", [], {}])
def test_schema_has_no_coercion_or_migration(value: JsonValue) -> None:
    document = required_document()
    document["schema_version"] = value
    with pytest.raises(SettingsError) as error:
        run(document)
    assert error.value.field == "schema_version"


@pytest.mark.parametrize(
    "field",
    [
        "schema_version",
        "compaction_keep_recent_turns",
        "automatic_compaction_enabled",
        "automatic_compaction_threshold_percent",
    ],
)
def test_required_fields_cannot_use_defaults(field: Field) -> None:
    document = required_document()
    del document[field]
    with pytest.raises(SettingsError) as error:
        run(document)
    assert error.value.field == field


@pytest.mark.parametrize(
    "field",
    [
        "automatic_compaction_enabled",
        "auto_event_enabled",
        "roteiro_enabled",
        "character_roteiro_alignment_enabled",
    ],
)
def test_boolean_fields_reject_truthy_and_falsy_nonbooleans(field: Field) -> None:
    invalid: list[JsonValue] = [None, 0, 1, 0.0, "false", "private-invalid-input", [], {}]
    for value in invalid:
        document = required_document()
        document[field] = value
        before = deepcopy(document)
        with pytest.raises(SettingsError) as error:
            run(document)
        assert error.value.field == field
        assert str(error.value) == f"{field} must be a boolean"  # src/config.py wording
        assert document == before


@pytest.mark.parametrize(
    "field",
    [
        "auto_event_base_probability",
        "auto_event_growth_per_quiet_turn",
        "auto_event_max_probability",
    ],
)
def test_probabilities_reject_wrong_types_outside_bounds_and_nonfinite(field: Field) -> None:
    invalid: list[JsonValue] = [
        None,
        True,
        False,
        "0.5",
        [],
        {},
        -0.01,
        1.01,
        float("nan"),
        float("inf"),
        -float("inf"),
    ]
    for value in invalid:
        document = required_document()
        document[field] = value
        with pytest.raises(SettingsError) as error:
            run(document)
        assert error.value.field == field


@pytest.mark.parametrize(
    "field,upper_invalid",
    [
        ("compaction_keep_recent_turns", None),
        ("automatic_compaction_threshold_percent", 101),
        ("autonomous_burst_max_beats", 25),
    ],
)
def test_integer_policies_reject_coercions_and_bounds(
    field: Field, upper_invalid: int | None
) -> None:
    invalid: list[JsonValue] = [None, True, False, 0, -1, 1.0, "1", [], {}]
    if upper_invalid is not None:
        invalid.append(upper_invalid)
    for value in invalid:
        document = required_document()
        document[field] = value
        with pytest.raises(SettingsError) as error:
            run(document)
        assert error.value.field == field


def test_null_and_nonstring_language_are_not_optional_absence() -> None:
    invalid: list[JsonValue] = [None, True, 1, 1.0, [], {}]
    for value in invalid:
        document = required_document()
        document["language"] = value
        with pytest.raises(SettingsError) as error:
            run(document)
        assert error.value.field == "language"


def test_ingress_is_deeply_detached_and_runs_share_no_policy_records() -> None:
    nested: list[JsonValue] = ["synthetic-secret"]
    document = required_document()
    document["providers"] = {"synthetic": {"values": nested}}
    before = deepcopy(document)
    pipe = Pipe.get(document).require_object()
    assert pipe.container.document == before
    assert pipe.container.document is not document
    nested.append("later-mutation")
    document["language"] = "English"
    assert pipe.container.document == before

    first = run(document)
    second = run(document)
    first.compaction.automatic_enabled = True
    first.auto_events.enabled = False
    first.direction.roteiro_enabled = True
    assert second.compaction.automatic_enabled is False
    assert second.auto_events.enabled is True
    assert second.direction.roteiro_enabled is False


def test_midpipeline_requires_schema_and_materialize_requires_all_slices() -> None:
    pipe = Pipe.get(required_document())
    with pytest.raises(RuntimeError):
        pipe.admit_schema(expected=2)
    pipe.require_object()
    with pytest.raises(RuntimeError):
        pipe.read_language(default="", allow_empty=True)
    with pytest.raises(RuntimeError):
        pipe.read_compaction(min_percent=1, max_percent=100)
    with pytest.raises(RuntimeError):
        pipe.read_auto_events(
            default_enabled=True, default_base=0.05, default_growth=0.12, default_max=0.85
        )
    with pytest.raises(RuntimeError):
        pipe.read_autonomy(default_limit=6, min_limit=1, max_limit=24)
    with pytest.raises(RuntimeError):
        pipe.read_direction(default_roteiro=False, default_alignment=False)
    with pytest.raises(RuntimeError):
        pipe.materialize()
    pipe.admit_schema(expected=2)
    pipe.read_compaction(min_percent=1, max_percent=100)
    pipe.read_auto_events(
        default_enabled=True, default_base=0.05, default_growth=0.12, default_max=0.85
    )
    pipe.read_autonomy(default_limit=6, min_limit=1, max_limit=24)
    pipe.read_direction(default_roteiro=False, default_alignment=False)
    with pytest.raises(RuntimeError):
        pipe.materialize()
    pipe.read_language(default="", allow_empty=True)
    assert pipe.materialize().language == ""


def test_failed_policy_validation_does_not_publish_partial_slice() -> None:
    document = required_document()
    document["auto_event_max_probability"] = 2
    pipe = Pipe.get(document).require_object().admit_schema(expected=2)
    pipe.read_language(default="", allow_empty=True)
    pipe.read_compaction(min_percent=1, max_percent=100)
    compaction = pipe.container.compaction
    with pytest.raises(SettingsError) as error:
        pipe.read_auto_events(
            default_enabled=True, default_base=0.05, default_growth=0.12, default_max=0.85
        )
    assert error.value.field == "auto_event_max_probability"
    assert pipe.container.auto_events is None
    assert pipe.container.compaction is compaction
    assert pipe.container.language == ""
    with pytest.raises(RuntimeError):
        pipe.materialize()
