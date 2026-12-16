from typing import TypedDict

from ..contracts import AutonomousBeatLimit, Probability, RecentTurnCount, ThresholdPercent


class Output(TypedDict):
    language: str
    compaction_keep_recent_turns: RecentTurnCount
    automatic_compaction_enabled: bool
    automatic_compaction_threshold_percent: ThresholdPercent
    auto_event_enabled: bool
    auto_event_base_probability: Probability
    auto_event_growth_per_quiet_turn: Probability
    auto_event_max_probability: Probability
    autonomous_burst_max_beats: AutonomousBeatLimit
    roteiro_enabled: bool
    character_roteiro_alignment_enabled: bool
