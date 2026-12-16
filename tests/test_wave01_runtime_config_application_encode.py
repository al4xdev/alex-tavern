"""Production application-field codec checks against src/config.py's flat schema2 fields."""

from copy import deepcopy

import pytest

from backend_logic.runtime.config.application.contracts import (
    ApplicationSettings,
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    Probability,
    RecentTurnCount,
    StoryDirection,
    ThresholdPercent,
)
from backend_logic.runtime.config.application.encode.contracts import Output
from backend_logic.runtime.config.application.encode.pipeline import Pipe
from backend_logic.runtime.config.application.encode.run import run


def settings() -> ApplicationSettings:
    return ApplicationSettings(
        language="Português",
        compaction=CompactionPolicy(RecentTurnCount(37), True, ThresholdPercent(61)),
        auto_events=AutoEventPolicy(True, Probability(0.19), Probability(0.07), Probability(0.83)),
        autonomous_burst_max_beats=AutonomousBeatLimit(13),
        direction=StoryDirection(True, False),
    )


def test_run_encodes_all_eleven_flat_source_fields_without_mutation() -> None:
    initial = settings()
    before = deepcopy(initial)
    expected = Output(
        language="Português",
        compaction_keep_recent_turns=RecentTurnCount(37),
        automatic_compaction_enabled=True,
        automatic_compaction_threshold_percent=ThresholdPercent(61),
        auto_event_enabled=True,
        auto_event_base_probability=Probability(0.19),
        auto_event_growth_per_quiet_turn=Probability(0.07),
        auto_event_max_probability=Probability(0.83),
        autonomous_burst_max_beats=AutonomousBeatLimit(13),
        roteiro_enabled=True,
        character_roteiro_alignment_enabled=False,
    )

    assert run(initial) == expected
    assert initial == before


def test_run_preserves_empty_false_zero_and_boundary_values() -> None:
    initial = ApplicationSettings(
        language="",
        compaction=CompactionPolicy(RecentTurnCount(1), False, ThresholdPercent(100)),
        auto_events=AutoEventPolicy(False, Probability(0.0), Probability(1.0), Probability(0.0)),
        autonomous_burst_max_beats=AutonomousBeatLimit(24),
        direction=StoryDirection(False, True),
    )
    expected = Output(
        language="",
        compaction_keep_recent_turns=RecentTurnCount(1),
        automatic_compaction_enabled=False,
        automatic_compaction_threshold_percent=ThresholdPercent(100),
        auto_event_enabled=False,
        auto_event_base_probability=Probability(0.0),
        auto_event_growth_per_quiet_turn=Probability(1.0),
        auto_event_max_probability=Probability(0.0),
        autonomous_burst_max_beats=AutonomousBeatLimit(24),
        roteiro_enabled=False,
        character_roteiro_alignment_enabled=True,
    )

    assert run(initial) == expected


def test_codec_does_not_add_policy_relationships_absent_from_source() -> None:
    initial = settings()
    initial.auto_events.base_probability = Probability(0.9)
    initial.auto_events.max_probability = Probability(0.2)
    initial.direction = StoryDirection(False, True)

    encoded = run(initial)

    assert encoded["auto_event_base_probability"] == 0.9
    assert encoded["auto_event_max_probability"] == 0.2
    assert encoded["roteiro_enabled"] is False
    assert encoded["character_roteiro_alignment_enabled"] is True


def test_encoded_snapshot_is_detached_from_input_and_each_materialization() -> None:
    initial = settings()
    pipe = Pipe.get(initial)
    assert pipe.container.fields is None
    assert pipe.encode_fields() is pipe
    snapshot = pipe.materialize()
    expected = snapshot.copy()

    initial.language = "English"
    initial.compaction.keep_recent_turns = RecentTurnCount(9)
    initial.auto_events.base_probability = Probability(0.8)
    initial.direction.character_alignment_enabled = True
    snapshot["language"] = "consumer edit"
    snapshot["auto_event_base_probability"] = Probability(0.0)

    assert pipe.materialize() == expected
    assert initial.language == "English"
    assert initial.auto_events.base_probability == 0.8
    assert run(initial)["language"] == "English"
    assert run(initial)["compaction_keep_recent_turns"] == 9
    assert run(initial)["character_roteiro_alignment_enabled"] is True


def test_encode_without_input_fails_without_creating_fields() -> None:
    pipe = Pipe()
    assert pipe.container.input is None
    assert pipe.container.fields is None

    with pytest.raises(RuntimeError, match="requires admitted settings"):
        pipe.encode_fields()

    assert pipe.container.fields is None


def test_materialize_without_encoding_fails_even_with_input() -> None:
    with pytest.raises(RuntimeError, match="requires completed fields"):
        Pipe().materialize()
    with pytest.raises(RuntimeError, match="requires completed fields"):
        Pipe.get(settings()).materialize()
