from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

from backend_logic.presentation.contracts import OutputFilter
from backend_logic.roles.character.act.contracts import ModelCall, WhisperGuardSink
from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.roles.director.planning.roteiro.contracts import RoteiroDecisionSink
from backend_logic.roles.drive.contracts import DriveDecision
from backend_logic.runtime.config.application.contracts import (
    AutoEventPolicy,
    AutonomousBeatLimit,
    RecentTurnCount,
    ThresholdPercent,
)
from backend_logic.runtime.config.providers.contracts import SentenceCount, TokenCount, WordCount
from backend_logic.sessions.compaction.automatic.gate.contracts import StatusLog
from backend_logic.sessions.compaction.complete.contracts import (
    AfterCommit as CompactionAfterCommit,
)
from backend_logic.sessions.compaction.complete.contracts import CompactLog
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.sessions.compaction.prepare.contracts import Compacted, Report
from backend_logic.sessions.compaction.prepare.preparation.contracts import (
    BeforeCommit as CompactionBeforeCommit,
)
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.turn.beat.contracts import (
    NarratorCallHook,
    NarratorContextHook,
    NarratorOutputHook,
    NarratorSchemaHook,
)
from backend_logic.sessions.turn.canon.contracts import CanonLog
from backend_logic.sessions.turn.input.contracts import InputFilter, InputObserver, Submission
from backend_logic.sessions.turn.speakers.contracts import (
    CharacterCallHook,
    CharacterOutputHook,
    SpeechDropSink,
)
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.resolution.contracts import StopReason

type AutomaticCompactionSummary = Report | Compacted | None


class NarratorResultHook(Protocol):
    async def __call__(
        self,
        state: SessionState,
        proposal: DirectorBeatProposal,
        turn_number: int,
        /,
    ) -> SessionState: ...


class TurnBeforeCommitHook(Protocol):
    async def __call__(self, state: SessionState, /) -> SessionState: ...


class TurnAfterCommitHook(Protocol):
    async def __call__(self, state: SessionState, /) -> None: ...


@dataclass(frozen=True, repr=False)
class TurnSettings:
    """Per-turn snapshot of the active configuration; no field has a role default.

    Built by `sessions.turn.settings.run` from the configuration captured for this
    request (ref Runner reads self.config per call). Blind prose uses
    `narrator_max_tokens` (ref prose.py:528); perspective calls derive their budgets
    from `character_max_tokens`/`summarizer_max_tokens`.
    """

    narrator_max_tokens: TokenCount
    character_max_tokens: TokenCount
    summarizer_max_tokens: TokenCount
    context_max: TokenCount
    narrator_min_words: WordCount
    character_max_sentences: SentenceCount
    language: str
    automatic_compaction_enabled: bool
    automatic_compaction_threshold_percent: ThresholdPercent
    compaction_keep_recent_turns: RecentTurnCount
    disposition_feedback_enabled: bool
    watcher_enabled: bool
    roteiro_enabled: bool
    character_roteiro_alignment_enabled: bool
    # Ref drive.evaluate_event_hazard config keys (auto_event_*).
    auto_events: AutoEventPolicy
    # Ref runner.player_turn: a forced speaker always means exactly one beat.
    autonomous_burst_max_beats: AutonomousBeatLimit


@dataclass(frozen=True, repr=False)
class TurnHooks:
    input_filter: InputFilter | None = None
    output_filter: OutputFilter | None = None
    narrator_context: NarratorContextHook | None = None
    narrator_schema: NarratorSchemaHook | None = None
    narrator_call: NarratorCallHook | None = None
    narrator_output: NarratorOutputHook | None = None
    narrator_result: NarratorResultHook | None = None
    character_call: CharacterCallHook | None = None
    character_output: CharacterOutputHook | None = None
    turn_before_commit: TurnBeforeCommitHook | None = None
    turn_after_commit: TurnAfterCommitHook | None = None
    compaction_before_commit: CompactionBeforeCommit | None = None
    compaction_after_commit: CompactionAfterCommit | None = None


type DirectorStageName = Literal[
    "preparation",
    "generation",
    "admission",
    "presentation",
    "resolution_total",
]
type DirectorStageStatus = Literal["ok", "failed", "cancelled"]


@dataclass(frozen=True)
class DirectorStageRecord:
    """Ref `log_director_stage` (runner.py 1146-1424): timings only, never text.

    The ref `proposal_round`/`discarded` stages belong to speculative Director
    prefetch, which this turn does not perform (it resolves candidates in order).
    """

    session_id: SessionId
    turn_number: int
    stage: DirectorStageName
    duration_ms: float
    front_id: str | None
    attempt: int
    status: DirectorStageStatus
    proposals: int


@dataclass(frozen=True)
class AutonomousBurstRecord:
    """Ref `log_burst`: emitted only when the burst budget exceeds one beat."""

    session_id: SessionId
    turn_number: int
    beat_count: int
    stop_reason: StopReason
    first_turn: int


@dataclass(frozen=True)
class UnansweredPlayerRecord:
    """Ref `log_unanswered_player`: first beat routed nobody after speech/action."""

    session_id: SessionId
    turn_number: int
    present_characters: int


@dataclass(frozen=True)
class DriveSchedulerRecord:
    """Ref `log_drive_decision` (runner.py 1794)."""

    session_id: SessionId
    turn_number: int
    decision: DriveDecision
    event_seed: str


@dataclass(frozen=True)
class WitnessClampRecord:
    """Ref `log_witness_clamp` (narrator.py 660-680): an audible event lost at least
    half of its proposed witnesses to the zone clamp."""

    session_id: SessionId
    turn_number: int
    subject_id: ActorId
    proposed: int
    kept: int


class DirectorStageLog(Protocol):
    def record(self, entry: DirectorStageRecord) -> None: ...


class AutonomousBurstLog(Protocol):
    def record(self, entry: AutonomousBurstRecord) -> None: ...


class UnansweredPlayerLog(Protocol):
    def record(self, entry: UnansweredPlayerRecord) -> None: ...


class DriveSchedulerLog(Protocol):
    def record(self, entry: DriveSchedulerRecord) -> None: ...


class WitnessClampLog(Protocol):
    def record(self, entry: WitnessClampRecord) -> None: ...


@dataclass(frozen=True, repr=False)
class TurnSinks:
    """Append-only observation ports; None means the caller records nothing."""

    status_log: StatusLog | None = None
    input_observer: InputObserver | None = None
    compact_log: CompactLog | None = None
    canon_log: CanonLog | None = None
    on_whisper_guard: WhisperGuardSink | None = None
    on_speech_drop: SpeechDropSink | None = None
    on_roteiro_decision: RoteiroDecisionSink | None = None
    director_stage: DirectorStageLog | None = None
    autonomous_burst: AutonomousBurstLog | None = None
    unanswered_player: UnansweredPlayerLog | None = None
    drive_scheduler: DriveSchedulerLog | None = None
    witness_clamp: WitnessClampLog | None = None


@dataclass(frozen=True, repr=False)
class EffectiveInputView:
    speech: str
    thought: str
    action: str


@dataclass(frozen=True, repr=False)
class ReaderCharacterResponse:
    character_id: ActorId
    speaker: str
    speech: str | None
    thought: str | None
    action_intent: str | None


@dataclass(frozen=True, repr=False)
class TurnBeat:
    """One accepted resolution of the input, as the reader may see it (ref beat dict)."""

    narration: str
    character_responses: list[ReaderCharacterResponse]
    next_speakers: list[ActorId | Literal["Narrator"]]
    turn_number: int


@dataclass(frozen=True, repr=False)
class TurnResult:
    """Ref player_turn result after `_reader_turn` + engine.output.

    The top-level narration/character_responses/next_speakers/turn_number repeat the
    LAST beat; with no accepted beat they are empty and turn_number is 0 (ref
    `_EMPTY_BEAT`). Every text is already projected for the controlled actor.
    """

    narration: str
    character_responses: list[ReaderCharacterResponse]
    next_speakers: list[ActorId | Literal["Narrator"]]
    turn_number: int
    beats: list[TurnBeat]
    burst_stop_reason: StopReason
    effective_input: EffectiveInputView | None
    automatic_compaction: AutomaticCompactionSummary
    transformed_fields: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    submission: Submission
    settings: TurnSettings


__all__ = [
    "AutomaticCompactionSummary",
    "Awaitable",
    "Callable",
    "Clock",
    "EffectiveInputView",
    "Input",
    "ModelCall",
    "NarratorResultHook",
    "ReaderCharacterResponse",
    "AutonomousBurstRecord",
    "DirectorStageRecord",
    "DriveSchedulerRecord",
    "TurnAfterCommitHook",
    "TurnBeat",
    "UnansweredPlayerRecord",
    "WitnessClampRecord",
    "TurnBeforeCommitHook",
    "TurnHooks",
    "TurnResult",
    "TurnSettings",
    "TurnSinks",
]
