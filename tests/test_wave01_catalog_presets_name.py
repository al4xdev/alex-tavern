"""Direct production name admission, using source-derived cases without old imports."""

import pytest

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.catalog.presets.errors import PresetValidationError
from backend_logic.catalog.presets.name.pipeline import Pipe
from backend_logic.catalog.presets.name.run import run


def test_run_strips_only_surrounding_whitespace_and_preserves_valid_names() -> None:
    cases = (
        ("a", "a"),
        ("0", "0"),
        (" \tlyra-nightfall\r\n", "lyra-nightfall"),
        ("\u2003lyra9\u00a0", "lyra9"),
        ("a" * 64, "a" * 64),
        ("0" + "-" * 62 + "9", "0" + "-" * 62 + "9"),
        # The source error says single hyphens, but its actual grammar admits repeats.
        ("a--b", "a--b"),
    )
    for initial, expected in cases:
        assert run(initial, max_length=64) == PresetName(expected)


def test_run_rejects_invalid_names_with_source_error_code_and_message() -> None:
    invalid_names = (
        "",
        " \t\r\n",
        "Lyra",
        "lyra nightfall",
        "lyra\nnightfall",
        "lyra\tnightfall",
        "lyra_nightfall",
        "-lyra",
        "lyra-",
        "-",
        "a" * 65,
        "../lyra",
        "lyra/other",
        "lyra\\other",
        "lyra.json",
        "lyrá",
        "１",
        "lyra\x00",
        "lyra\u200b",
    )
    for initial in invalid_names:
        with pytest.raises(PresetValidationError) as caught:
            run(initial, max_length=64)
        assert caught.value.code == "invalid_preset_name"
        assert str(caught.value) == (
            "Preset name must use 1-64 lowercase letters, numbers, or single hyphens."
        )


def test_length_limit_is_applied_after_normalization_without_relaxing_grammar() -> None:
    assert run("  abcd  ", max_length=4) == PresetName("abcd")
    for initial, limit in (("abcde", 4), ("a", 0), ("a" * 65, 100)):
        with pytest.raises(PresetValidationError) as caught:
            run(initial, max_length=limit)
        assert caught.value.code == "invalid_preset_name"


def test_stages_preserve_input_and_materialization_reuses_admitted_name() -> None:
    pipe = Pipe.get("  lyra-7  ")
    assert pipe.container.normalized is None
    assert pipe.container.name is None
    assert pipe.strip_whitespace() is pipe
    assert pipe.container.input == "  lyra-7  "
    assert pipe.container.normalized == "lyra-7"
    assert pipe.container.name is None
    assert pipe.validate_grammar(pattern=r"[a-z0-9-]+", max_length=64) is pipe
    assert pipe.materialize() == PresetName("lyra-7")
    assert pipe.materialize() is pipe.container.name
    assert pipe.container.normalized == "lyra-7"
    assert pipe.container.input == "  lyra-7  "
    assert Pipe().container is not pipe.container


def test_validation_uses_supplied_fullmatch_and_does_not_admit_partial_names() -> None:
    pipe = Pipe.get("ab9").strip_whitespace()
    with pytest.raises(PresetValidationError):
        pipe.validate_grammar(pattern="[a-z]+", max_length=64)
    assert pipe.container.normalized == "ab9"
    assert pipe.container.name is None
    with pytest.raises(RuntimeError, match="requires an admitted name"):
        pipe.materialize()


def test_missing_stage_state_fails_explicitly() -> None:
    with pytest.raises(RuntimeError, match="requires input"):
        Pipe().strip_whitespace()
    with pytest.raises(RuntimeError, match="requires normalized input"):
        Pipe.get("lyra").validate_grammar(pattern="[a-z]+", max_length=64)
    with pytest.raises(RuntimeError, match="requires an admitted name"):
        Pipe.get("lyra").strip_whitespace().materialize()
