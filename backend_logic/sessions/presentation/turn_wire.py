"""The retained "turn" entry of presentation.json: a viewer-projected `TurnResult`.

The shape is the Source's retained turn payload (runner.py 2898-3039, `_reader_turn`
output under presentation schema 1): the turn response without `error`. Only the
controlled actor's projection is ever written here, never the canonical beats, so the
document carries no other viewer's private text. Decoding is exact (`storage.wire`):
every key present, no unknown key, closed vocabularies; nothing is defaulted.
"""

from typing import Literal

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.prepare.contracts import Compacted, Report
from backend_logic.sessions.turn.execute.contracts import (
    AutomaticCompactionSummary,
    EffectiveInputView,
    ReaderCharacterResponse,
    TurnBeat,
    TurnResult,
)
from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, WireError, array, integer
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.resolution.contracts import StopReason

type Wire = dict[str, JsonValue]

TURN = (
    "narration",
    "character_responses",
    "next_speakers",
    "beats",
    "burst_stop_reason",
    "turn_number",
    "effective_input",
    "transformed_fields",
    "automatic_compaction",
)
BEAT = ("narration", "character_responses", "next_speakers", "turn_number")
RESPONSE = ("character_id", "speaker", "speech", "thought", "action_intent")
EFFECTIVE_INPUT = ("speech", "thought", "action")
REPORT = (
    "status",
    "compacted",
    "trigger",
    "reason",
    "estimated_context_tokens",
    "threshold_tokens",
    "context_max",
    "undo_depth",
)
COMPACTED = (
    "status",
    "compacted",
    "trigger",
    "reason",
    "compaction_id",
    "cutoff_turn_number",
    "evicted_records",
    "kept_records",
    "estimated_context_tokens",
    "threshold_tokens",
    "context_max",
    "undo_depth",
)


def _encode_response(item: ReaderCharacterResponse) -> Wire:
    return {
        "character_id": item.character_id,
        "speaker": item.speaker,
        "speech": item.speech,
        "thought": item.thought,
        "action_intent": item.action_intent,
    }


def _encode_speakers(speakers: list[ActorId | Literal["Narrator"]]) -> list[JsonValue]:
    return [str(speaker) for speaker in speakers]


def _encode_compaction(summary: AutomaticCompactionSummary) -> Wire | None:
    if summary is None:
        return None
    if isinstance(summary, Report):
        return {
            "status": summary.status,
            "compacted": False,
            "trigger": summary.trigger,
            "reason": summary.reason,
            "estimated_context_tokens": summary.estimated_context,
            "threshold_tokens": summary.threshold,
            "context_max": summary.context_max,
            "undo_depth": summary.undo_depth,
        }
    return {
        "status": "compacted",
        "compacted": True,
        "trigger": summary.trigger,
        "reason": None,
        "compaction_id": summary.compaction_id,
        "cutoff_turn_number": summary.cutoff_turn_number,
        "evicted_records": summary.evicted_records,
        "kept_records": summary.kept_records,
        "estimated_context_tokens": summary.estimated_context,
        "threshold_tokens": summary.threshold,
        "context_max": summary.context_max,
        "undo_depth": summary.undo_depth,
    }


def encode_turn(result: TurnResult) -> Wire:
    effective = result.effective_input
    return {
        "narration": result.narration,
        "character_responses": [_encode_response(item) for item in result.character_responses],
        "next_speakers": _encode_speakers(result.next_speakers),
        "beats": [
            {
                "narration": beat.narration,
                "character_responses": [
                    _encode_response(item) for item in beat.character_responses
                ],
                "next_speakers": _encode_speakers(beat.next_speakers),
                "turn_number": beat.turn_number,
            }
            for beat in result.beats
        ],
        "burst_stop_reason": result.burst_stop_reason.value,
        "turn_number": result.turn_number,
        "effective_input": (
            None
            if effective is None
            else {
                "speech": effective.speech,
                "thought": effective.thought,
                "action": effective.action,
            }
        ),
        "transformed_fields": list(result.transformed_fields),
        "automatic_compaction": _encode_compaction(result.automatic_compaction),
    }


def _decode_response(value: JsonValue, path: str) -> ReaderCharacterResponse:
    fields = Fields(value, path, RESPONSE)
    return ReaderCharacterResponse(
        character_id=ActorId(fields.string("character_id")),
        speaker=fields.string("speaker"),
        speech=fields.optional_string("speech"),
        thought=fields.optional_string("thought"),
        action_intent=fields.optional_string("action_intent"),
    )


def _decode_responses(fields: Fields) -> list[ReaderCharacterResponse]:
    return [
        _decode_response(item, f"{fields.at('character_responses')}[{index}]")
        for index, item in enumerate(fields.array("character_responses"))
    ]


def _decode_speakers(fields: Fields) -> list[ActorId | Literal["Narrator"]]:
    return [
        "Narrator" if item == "Narrator" else ActorId(item)
        for item in fields.strings("next_speakers")
    ]


def _decode_beat(value: JsonValue, path: str) -> TurnBeat:
    fields = Fields(value, path, BEAT)
    return TurnBeat(
        narration=fields.string("narration"),
        character_responses=_decode_responses(fields),
        next_speakers=_decode_speakers(fields),
        turn_number=fields.integer("turn_number"),
    )


def _stop_reason(fields: Fields) -> StopReason:
    raw = fields.string("burst_stop_reason")
    for reason in StopReason:
        if reason.value == raw:
            return reason
    raise WireError(f"{fields.at('burst_stop_reason')} must be a stop reason")


def _trigger(fields: Fields) -> Literal["manual", "automatic"]:
    match fields.string("trigger"):
        case "manual" | "automatic" as trigger:
            return trigger
    raise WireError(f"{fields.at('trigger')} must be manual or automatic")


def _skip_status(
    fields: Fields,
) -> Literal["not_needed", "blocked_by_retention_window", "failed"]:
    match fields.string("status"):
        case "not_needed" | "blocked_by_retention_window" | "failed" as status:
            return status
    raise WireError(f"{fields.at('status')} must be a non-compacted status")


def _estimated(fields: Fields) -> EstimatedTokens | None:
    value = fields.value("estimated_context_tokens")
    if value is None:
        return None
    return EstimatedTokens(integer(value, fields.at("estimated_context_tokens")))


def _threshold(fields: Fields) -> TokenCount | None:
    value = fields.value("threshold_tokens")
    if value is None:
        return None
    return TokenCount(integer(value, fields.at("threshold_tokens")))


def _decode_compaction(value: JsonValue, path: str) -> AutomaticCompactionSummary:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise WireError(f"{path} must be an object or null")
    # `compacted` selects the closed alternative; each then admits its exact key set.
    if value.get("compacted") is False:
        report = Fields(value, path, REPORT)
        return Report(
            status=_skip_status(report),
            trigger=_trigger(report),
            reason=report.string("reason"),
            estimated_context=_estimated(report),
            threshold=_threshold(report),
            context_max=TokenCount(report.integer("context_max")),
            undo_depth=report.integer("undo_depth"),
        )
    if value.get("compacted") is True:
        done = Fields(value, path, COMPACTED)
        if done.string("status") != "compacted" or done.value("reason") is not None:
            raise WireError(f"{path} must report status compacted without a reason")
        return Compacted(
            trigger=_trigger(done),
            compaction_id=done.string("compaction_id"),
            cutoff_turn_number=done.integer("cutoff_turn_number"),
            evicted_records=done.integer("evicted_records"),
            kept_records=done.integer("kept_records"),
            estimated_context=_estimated(done),
            threshold=_threshold(done),
            context_max=TokenCount(done.integer("context_max")),
            undo_depth=done.integer("undo_depth"),
        )
    raise WireError(f"{path}.compacted must be a boolean")


def _decode_effective(value: JsonValue, path: str) -> EffectiveInputView | None:
    if value is None:
        return None
    fields = Fields(value, path, EFFECTIVE_INPUT)
    return EffectiveInputView(
        fields.string("speech"), fields.string("thought"), fields.string("action")
    )


def decode_turn(value: JsonValue, path: str) -> TurnResult:
    fields = Fields(value, path, TURN)
    return TurnResult(
        narration=fields.string("narration"),
        character_responses=_decode_responses(fields),
        next_speakers=_decode_speakers(fields),
        turn_number=fields.integer("turn_number"),
        beats=[
            _decode_beat(item, f"{fields.at('beats')}[{index}]")
            for index, item in enumerate(array(fields.value("beats"), fields.at("beats")))
        ],
        burst_stop_reason=_stop_reason(fields),
        effective_input=_decode_effective(
            fields.value("effective_input"), fields.at("effective_input")
        ),
        automatic_compaction=_decode_compaction(
            fields.value("automatic_compaction"), fields.at("automatic_compaction")
        ),
        transformed_fields=tuple(fields.strings("transformed_fields")),
    )
