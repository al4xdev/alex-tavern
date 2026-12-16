import json
from typing import Self

from backend_logic.sessions.compaction.automatic.gate.contracts import StatusRecord
from backend_logic.sessions.compaction.complete.contracts import CompactRecord
from backend_logic.sessions.compaction.restore.contracts import RestoreRecord
from backend_logic.sessions.presence.set.contracts import PresenceChangeRecord
from backend_logic.sessions.presence.undo.contracts import PresenceUndoRecord
from backend_logic.sessions.setup.contracts import SetupChangeRecord
from backend_logic.sessions.start.contracts import ContractWarningRecord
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
from backend_logic.sessions.undo.contracts import UndoRecord
from backend_logic.storage.files import FileStore, JsonValue

from ..contracts import JOURNAL_FORMAT_VERSION, journal_path
from ..encode.contracts import EncodedLine
from ..write import append_line
from .container import Container
from .contracts import (
    AudibleSpeechDrop,
    CommandInput,
    CommandResult,
    Event,
    Receipt,
    RoteiroReplan,
    WhisperOutputGuard,
)


def _fields(event: Event) -> tuple[str, int, dict[str, JsonValue]]:
    """(source agent label, envelope turn_number, source fields) for each closed kind."""
    match event:
        case SubmittedObservation():
            texts = event.texts
            return (
                "turn_input",
                event.turn_number,
                {
                    "input": {
                        "speech": texts.speech,
                        "thought": texts.thought,
                        "action": texts.action,
                        "force_speaker": event.requested_force_speaker,
                        "event": texts.event,
                        "skip": event.skip,
                    }
                },
            )
        case EffectiveObservation():
            texts = event.texts
            return (
                "turn_input_effective",
                event.turn_number,
                {
                    # Source EngineInput.logged_input(): texts + REQUESTED force + skip.
                    "input": {
                        "speech": texts.speech,
                        "thought": texts.thought,
                        "action": texts.action,
                        "event": texts.event,
                        "force_speaker": event.requested_force_speaker,
                        "skip": event.skip,
                    },
                    "effective_force_speaker": event.effective_force_speaker,
                    "transformed_fields": list(event.transformed_fields),
                },
            )
        case CommandInput():
            return (
                "command_input",
                event.turn_number,
                {
                    "operation_id": event.operation_id,
                    "command": event.command,
                    "plugin_id": event.plugin_id,
                    "plugin_version": event.plugin_version,
                    "input": event.input,
                },
            )
        case CommandResult():
            return (
                "command_result",
                event.turn_number,
                {
                    "operation_id": event.operation_id,
                    "command": event.command,
                    "plugin_id": event.plugin_id,
                    "plugin_version": event.plugin_version,
                    "status": event.status,
                    "result_kind": event.result_kind,
                    "error_type": event.error_type,
                    "error": event.error,
                },
            )
        case WhisperOutputGuard():
            return (
                "whisper_output_guard",
                event.turn_number,
                {
                    "character_id": event.character_id,
                    "outcome": event.outcome,
                    "leaked_tokens": list(event.leaked_tokens),
                    "attempt_number": event.attempt_number,
                },
            )
        case AudibleSpeechDrop():
            return (
                "audible_speech_drop",
                event.turn_number,
                {"subject_id": event.subject_id, "reason": event.reason, "detail": event.detail},
            )
        case ZoneLinkDroppedEvent():
            return (
                "zone_link_dropped",
                event.turn_number,
                {"zone": event.zone, "dropped": list(event.dropped)},
            )
        case SiblingZonesLinkedEvent():
            # Source logs this edge with turn 0: it is created outside a turn's numbering.
            return (
                "sibling_zones_linked",
                0,
                {"zone": event.zone, "other": event.other, "prefix": event.prefix},
            )
        case WitnessClampRecord():
            lost = (
                round((event.proposed - event.kept) / event.proposed, 3) if event.proposed else 0.0
            )
            return (
                "witness_clamp",
                event.turn_number,
                {
                    "subject_id": event.subject_id,
                    "proposed": event.proposed,
                    "kept": event.kept,
                    "lost_share": lost,
                },
            )
        case UndoRecord():
            return ("undo", event.turn_number, {"removed_records": event.removed})
        case CompactRecord():
            return (
                "compact",
                event.turn_number,
                {
                    "status": "compacted",
                    "trigger": event.trigger,
                    "checkpoint_id": event.checkpoint_id,
                    "cutoff_turn_number": event.cutoff_turn_number,
                    "evicted_records": event.evicted_records,
                    "kept_records": event.kept_records,
                    "estimated_context_tokens": (
                        None if event.estimated_context is None else int(event.estimated_context)
                    ),
                    "threshold_tokens": None if event.threshold is None else int(event.threshold),
                },
            )
        case DriveSchedulerRecord():
            return (
                "drive_scheduler",
                event.turn_number,
                {
                    "fired": event.decision.fired,
                    "probability": event.decision.probability,
                    "quiet_turns": event.decision.quiet_turns,
                    "roll": event.decision.roll,
                    "event_seed": event.event_seed,
                },
            )
        case ContractWarningRecord():
            return (
                "scenario_contract",
                0,
                {"status": "operator_ontology", "phrases": list(event.phrases)},
            )
        case TimeSkipEvent():
            return (
                "time_skip",
                event.turn_number,
                {
                    "ticks": event.ticks,
                    "summary": event.summary,
                    "narrative_tick_after": event.narrative_tick_after,
                },
            )
        case DirectorStageRecord():
            return (
                "director_stage",
                event.turn_number,
                {
                    "stage": event.stage,
                    "duration_ms": event.duration_ms,
                    "front_id": event.front_id,
                    "attempt": event.attempt,
                    "status": event.status,
                    "proposals": event.proposals,
                },
            )
        case AutonomousBurstRecord():
            return (
                "autonomous_burst",
                event.turn_number,
                {
                    "beat_count": event.beat_count,
                    "first_turn": event.first_turn,
                    "stop_reason": event.stop_reason.value,
                },
            )
        case UnansweredPlayerRecord():
            return (
                "unanswered_player",
                event.turn_number,
                {"present_characters": event.present_characters},
            )
        case RoteiroReplan():
            return (
                "roteiro_replan",
                event.turn_number,
                {
                    "action": event.action,
                    "reason": event.reason,
                    "front_ids": list(event.front_ids),
                    "front_revision": event.front_revision,
                    "evidence_event_ids": list(event.evidence_event_ids),
                },
            )
        case StatusRecord():
            failure = event.failure
            return (
                "compaction_status",
                event.turn_number,
                {
                    "status": event.status,
                    "trigger": "automatic",
                    "estimated_context_tokens": int(event.estimated_context),
                    "threshold_tokens": int(event.threshold),
                    "reason": event.reason,
                    # Source never writes the message: it may carry the private summary.
                    "error": None,
                    "error_type": None if failure is None else failure.error_type,
                    "error_repr": None if failure is None else failure.error_repr,
                },
            )
        case RestoreRecord():
            return (
                "restore_compaction",
                event.turn_number,
                {"restored": event.restored, "reason": event.reason},
            )
        case PresenceChangeRecord():
            return (
                "presence_change",
                event.turn_number,
                {
                    "origin": event.origin,
                    "changed_ids": list(event.changed_ids),
                    "revision": event.revision,
                    "edit_id": event.edit_id,
                },
            )
        case PresenceUndoRecord():
            return (
                "presence_undo",
                event.turn_number,
                {"restored": event.restored, "reason": event.reason},
            )
        case SetupChangeRecord():
            return (
                "session_setup_change",
                event.turn_number,
                {"revision": event.revision, "fields": list(event.fields)},
            )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Event) -> Self:
        pipe = cls()
        pipe.container.input = initial
        # Identity validation precedes encoding and any filesystem effect.
        pipe.container.relative = journal_path(initial.session_id)
        return pipe

    def project(self, *, recorded_at: str) -> Self:
        """Source `_emit` envelope (ts, session_id, turn_number, agent) + own fields.

        `agent` keeps the source event label because the debug drawer and analysis
        tools dispatch on it; `kind: "event"` separates the family from llm_attempt.
        Event fields never override the envelope (no source event declares such a key).
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Journal event projection requires input")
        agent, turn_number, fields = _fields(initial)
        self.container.document = {
            "evidence_version": JOURNAL_FORMAT_VERSION,
            "kind": "event",
            "ts": recorded_at,
            "session_id": initial.session_id,
            "turn_number": turn_number,
            "agent": agent,
            "classification": "owner_private",
            **fields,
        }
        return self

    def serialize(self) -> Self:
        document = self.container.document
        if document is None:
            raise RuntimeError("Journal event serialization requires a projected document")
        text = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self.container.line = EncodedLine((text + "\n").encode("utf-8"))
        return self

    def append(self, *, store: FileStore) -> Self:
        relative, line = self.container.relative, self.container.line
        if relative is None or line is None:
            raise RuntimeError("Journal event append requires an encoded line")
        self.container.receipt = Receipt(append_line(store, relative, line))
        return self

    def materialize(self) -> Receipt:
        if self.container.receipt is None:
            raise RuntimeError("Journal event append has not completed")
        return self.container.receipt
