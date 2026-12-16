from backend_logic.roles.character.act.contracts import WhisperGuardOutcome
from backend_logic.roles.director.planning.roteiro.contracts import DecisionAction
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.turn.execute.contracts import TurnSinks
from backend_logic.sessions.turn.input.contracts import EffectiveObservation, SubmittedObservation
from backend_logic.sessions.turn.speakers.contracts import SpeechDropReason
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId

from ..contracts import RecordedAt
from .contracts import AudibleSpeechDrop, Event, RoteiroReplan, WhisperOutputGuard
from .run import run as append_event


class JournalEvents:
    """The real binding of every synchronous event port to ONE runtime's journal.

    `record` (positional-only, accepting the closed Event union) satisfies each
    producer's `record(entry)` port: UndoLog, RestoreLog, CompactLog, StatusLog,
    PresenceChangeLog, PresenceUndoLog, SetupChangeLog, ContractWarningLog, CanonLog.
    The turn.execute `record` ports (DirectorStageLog, AutonomousBurstLog,
    UnansweredPlayerLog, DriveSchedulerLog, WitnessClampLog) take their producer records.
    `submitted`/`effective` satisfy turn.input InputObserver; `whisper_guard`,
    `speech_drop` and `roteiro_decision` satisfy the call-style sinks, which own no
    record type, so the journal records are their only persisted shape. Holds borrowed runtime
    resources only; failures propagate to the producer, whose phase decides whether
    that aborts a draft (pre-commit) or is reported after commit.
    """

    def __init__(self, *, store: FileStore, locks: LockRegistry, recorded_at: RecordedAt) -> None:
        self._store = store
        self._locks = locks
        self._recorded_at = recorded_at

    def as_turn_sinks(self) -> TurnSinks:
        """Every turn evidence port bound to this journal; none is left as a no-op."""
        return TurnSinks(
            status_log=self,
            input_observer=self,
            compact_log=self,
            canon_log=self,
            on_whisper_guard=self.whisper_guard,
            on_speech_drop=self.speech_drop,
            on_roteiro_decision=self.roteiro_decision,
            director_stage=self,
            autonomous_burst=self,
            unanswered_player=self,
            drive_scheduler=self,
            witness_clamp=self,
        )

    def record(self, entry: Event, /) -> None:
        append_event(entry, store=self._store, locks=self._locks, recorded_at=self._recorded_at)

    def submitted(self, initial: SubmittedObservation) -> None:
        self.record(initial)

    def effective(self, initial: EffectiveObservation) -> None:
        self.record(initial)

    def whisper_guard(
        self,
        session_id: SessionId,
        turn_number: int,
        character_id: ActorId,
        outcome: WhisperGuardOutcome,
        leaked_tokens: tuple[str, ...],
        attempt_number: int,
        /,
    ) -> None:
        self.record(
            WhisperOutputGuard(
                session_id, turn_number, character_id, outcome, leaked_tokens, attempt_number
            )
        )

    def speech_drop(
        self,
        session_id: SessionId,
        turn_number: int,
        subject_id: ActorId,
        reason: SpeechDropReason,
        detail: str,
        /,
    ) -> None:
        self.record(AudibleSpeechDrop(session_id, turn_number, subject_id, reason, detail))

    def roteiro_decision(
        self,
        session_id: SessionId,
        turn_number: int,
        action: DecisionAction,
        reason: str,
        front_ids: tuple[str, ...],
        front_revision: int,
        evidence_event_ids: tuple[str, ...],
        /,
    ) -> None:
        self.record(
            RoteiroReplan(
                session_id,
                turn_number,
                action,
                reason,
                front_ids,
                front_revision,
                evidence_event_ids,
            )
        )
