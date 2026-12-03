"""Closed non-LLM event line kinds of the journal (format 2).

Source anchors: every `log_*` emitter in `src/llm/debug_log.py` except `log_llm_call`.
Where a destination producer already declares its port record, that record IS the line
alternative (encoded field by field in event.pipeline, so a producer change cannot
silently reshape the file). The remaining records below are the journal-owned persisted
contract for source events whose producers expose call-style sinks (whisper guard,
speech drop, roteiro decision) or no port yet (commands); they mirror the source
emitter arguments exactly and carry their own routing envelope.

Every alternative is owner_private evidence (it may contain private thought, whisper
tokens or plugin metadata). It is never model context and never a reader projection.
"""

from dataclasses import dataclass
from typing import Literal

from backend_logic.roles.character.act.contracts import WhisperGuardOutcome
from backend_logic.roles.director.planning.roteiro.contracts import DecisionAction
from backend_logic.sessions.compaction.automatic.gate.contracts import StatusRecord
from backend_logic.sessions.compaction.complete.contracts import CompactRecord
from backend_logic.sessions.compaction.restore.contracts import RestoreRecord
from backend_logic.sessions.presence.set.contracts import PresenceChangeRecord
from backend_logic.sessions.presence.undo.contracts import PresenceUndoRecord
from backend_logic.sessions.setup.contracts import SetupChangeRecord
from backend_logic.sessions.start.contracts import ContractWarningRecord
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.turn.canon.contracts import (
    SiblingZonesLinkedEvent,
    TimeSkipEvent,
    ZoneLinkDroppedEvent,
)
from backend_logic.sessions.turn.execute.contracts import (
    AutonomousBurstRecord,
    DirectorStageRecord,
    DriveSchedulerRecord,
    UnansweredPlayerRecord,
    WitnessClampRecord,
)
from backend_logic.sessions.turn.input.contracts import EffectiveObservation, SubmittedObservation
from backend_logic.sessions.turn.speakers.contracts import SpeechDropReason
from backend_logic.sessions.undo.contracts import UndoRecord
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId


@dataclass(frozen=True, repr=False)
class WhisperOutputGuard:
    """Source `log_whisper_output_guard`; leaked_tokens are private whisper material."""

    session_id: SessionId
    turn_number: int
    character_id: ActorId
    outcome: WhisperGuardOutcome
    leaked_tokens: tuple[str, ...]
    attempt_number: int


@dataclass(frozen=True, repr=False)
class AudibleSpeechDrop:
    """Source `log_audible_speech_drop`; detail is the refused line (source caps 160)."""

    session_id: SessionId
    turn_number: int
    subject_id: ActorId
    reason: SpeechDropReason
    detail: str


@dataclass(frozen=True)
class RoteiroReplan:
    """Source `log_roteiro_decision` (agent `roteiro_replan`)."""

    session_id: SessionId
    turn_number: int
    action: DecisionAction
    reason: str
    front_ids: tuple[str, ...]
    front_revision: int
    evidence_event_ids: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class CommandInput:
    """Source `log_command_input`. `input` is the plugin's own log_metadata document
    (never uploaded Base64): opaque external JSON at the plugin boundary."""

    session_id: SessionId
    turn_number: int
    operation_id: str
    command: str
    plugin_id: str
    plugin_version: str
    input: dict[str, JsonValue]


@dataclass(frozen=True, repr=False)
class CommandResult:
    """Source `log_command_result`; error is present only with status "error"."""

    session_id: SessionId
    turn_number: int
    operation_id: str
    command: str
    plugin_id: str
    plugin_version: str
    status: Literal["ok", "error"]
    result_kind: str
    error_type: str | None
    error: str | None


type Event = (
    SubmittedObservation
    | EffectiveObservation
    | CommandInput
    | CommandResult
    | WhisperOutputGuard
    | AudibleSpeechDrop
    | ZoneLinkDroppedEvent
    | SiblingZonesLinkedEvent
    | WitnessClampRecord
    | UndoRecord
    | CompactRecord
    | DriveSchedulerRecord
    | ContractWarningRecord
    | TimeSkipEvent
    | DirectorStageRecord
    | AutonomousBurstRecord
    | UnansweredPlayerRecord
    | RoteiroReplan
    | StatusRecord
    | RestoreRecord
    | PresenceChangeRecord
    | PresenceUndoRecord
    | SetupChangeRecord
)


@dataclass(frozen=True)
class Receipt:
    """Bytes handed to the kernel in one O_APPEND descriptor; NOT an fsync claim."""

    size_bytes: int


class JournalBusyError(RuntimeError):
    """A coroutine is suspended inside journal_lock while a synchronous event writes.

    By construction no journal critical section awaits except session delete, which
    also holds the session lock every event producer's operation holds; reaching this
    means a caller broke that precondition. Never silently skipped.
    """

    def __init__(self) -> None:
        super().__init__("Evidence journal is busy; event producers must hold the session lock")
