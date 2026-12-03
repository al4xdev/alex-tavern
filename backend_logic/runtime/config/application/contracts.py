from dataclasses import dataclass
from typing import Literal, NewType

RecentTurnCount = NewType("RecentTurnCount", int)
ThresholdPercent = NewType("ThresholdPercent", int)
Probability = NewType("Probability", float)
AutonomousBeatLimit = NewType("AutonomousBeatLimit", int)

type Field = Literal[
    "schema_version",
    "language",
    "compaction_keep_recent_turns",
    "automatic_compaction_enabled",
    "automatic_compaction_threshold_percent",
    "auto_event_enabled",
    "auto_event_base_probability",
    "auto_event_growth_per_quiet_turn",
    "auto_event_max_probability",
    "autonomous_burst_max_beats",
    "roteiro_enabled",
    "character_roteiro_alignment_enabled",
]


class SettingsError(ValueError):
    """Field identity plus the source ConfigValidationError wording (src/config.py)."""

    def __init__(self, field: Field | None, message: str | None = None) -> None:
        super().__init__(
            message
            if message is not None
            else "Invalid application settings"
            if field is None
            else f"Invalid {field}"
        )
        self.field = field


@dataclass
class CompactionPolicy:
    keep_recent_turns: RecentTurnCount
    automatic_enabled: bool
    threshold_percent: ThresholdPercent


@dataclass
class AutoEventPolicy:
    enabled: bool
    base_probability: Probability
    growth_per_quiet_turn: Probability
    max_probability: Probability


@dataclass
class StoryDirection:
    roteiro_enabled: bool
    character_alignment_enabled: bool


@dataclass
class ApplicationSettings:
    """Application slice only, NOT a complete validated or persisted config.

    No provider identity, endpoint, credentials or adapter settings are admitted here.
    The owning config process must separately admit every provider and selected identity
    before loading/publishing a complete config. NewType constructors do not validate bounds.
    """

    language: str
    compaction: CompactionPolicy
    auto_events: AutoEventPolicy
    autonomous_burst_max_beats: AutonomousBeatLimit
    direction: StoryDirection
