"""Narrative fronts (Source narrative_fronts.py 23-103; dict_to_front_state 513, _front_value 106).

Shape only, like the Source `_front_value(wire=True)`: exact fields, closed `Literal`
members, exact str/int. Counters, the decision DAG, receipt legality and reference
admission belong to world/fronts/validate and run after decoding. Keys keep the Source
dataclass field order.
"""

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, WireError
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import (
    BeatStatus,
    EventKind,
    FrontBeat,
    FrontEvent,
    FrontState,
    FrontStatus,
    NarrativeFront,
    PendingDecision,
)

from . import Wire
from .physical import decode_condition, decode_receipt, encode_condition, encode_receipt

DECISION = (
    "decision_id",
    "front_id",
    "actor_id",
    "question",
    "depends_on",
    "status",
    "resolution_event_id",
    "reason",
)
BEAT = (
    "beat_id",
    "objective",
    "exit_condition",
    "status",
    "evidence_event_ids",
    "resolutions_elapsed",
    "budget_resolutions",
    "physical_conditions",
    "attained_conditions",
    "disposition_reason",
    "successor_ids",
)
FRONT = ("front_id", "label", "situation", "participants", "status", "fact_references", "beats")
EVENT = (
    "event_id",
    "origin_front_id",
    "affected_front_ids",
    "event_kind",
    "physical_changes",
    "content",
    "public_reference",
    "witness_ids",
    "delivered_front_ids",
    "turn_number",
)
STATE = ("revision", "fronts", "events", "decisions", "scheduler_cursor")


def _front_status(value: str, path: str) -> FrontStatus:
    match value:
        case "active" | "suspended" | "closed":
            return value
    raise WireError(f"{path} must be a front status")


def _beat_status(value: str, path: str) -> BeatStatus:
    match value:
        case "active" | "completed" | "abandoned" | "replaced" | "suspended":
            return value
    raise WireError(f"{path} must be a beat status")


def _event_kind(value: str, path: str) -> EventKind:
    match value:
        case (
            "observation"
            | "audible_speech"
            | "identity_claim"
            | "physical_outcome"
            | "scene_change"
        ):
            return value
    raise WireError(f"{path} must be an event kind")


def _actors(fields: Fields, key: str) -> list[ActorId]:
    return [ActorId(item) for item in fields.strings(key)]


def _items(fields: Fields, key: str) -> list[tuple[JsonValue, str]]:
    return [(item, f"{fields.at(key)}[{index}]") for index, item in enumerate(fields.array(key))]


def _decision(value: JsonValue, path: str) -> PendingDecision:
    fields = Fields(value, path, DECISION)
    match fields.string("status"):
        case "pending" | "answered" | "invalidated" as status:
            pass
        case _:
            raise WireError(f"{fields.at('status')} must be a decision status")
    return PendingDecision(
        fields.string("decision_id"),
        fields.optional_string("front_id"),
        ActorId(fields.string("actor_id")),
        fields.string("question"),
        fields.strings("depends_on"),
        status,
        fields.optional_string("resolution_event_id"),
        fields.string("reason"),
    )


def _beat(value: JsonValue, path: str) -> FrontBeat:
    fields = Fields(value, path, BEAT)
    return FrontBeat(
        fields.string("beat_id"),
        fields.string("objective"),
        fields.string("exit_condition"),
        _beat_status(fields.string("status"), fields.at("status")),
        fields.strings("evidence_event_ids"),
        fields.integer("resolutions_elapsed"),
        fields.integer("budget_resolutions"),
        [decode_condition(item, where) for item, where in _items(fields, "physical_conditions")],
        [decode_condition(item, where) for item, where in _items(fields, "attained_conditions")],
        fields.string("disposition_reason"),
        fields.strings("successor_ids"),
    )


def _front(value: JsonValue, path: str) -> NarrativeFront:
    fields = Fields(value, path, FRONT)
    return NarrativeFront(
        fields.string("front_id"),
        fields.string("label"),
        fields.string("situation"),
        _actors(fields, "participants"),
        _front_status(fields.string("status"), fields.at("status")),
        fields.strings("fact_references"),
        [_beat(item, where) for item, where in _items(fields, "beats")],
    )


def _event(value: JsonValue, path: str) -> FrontEvent:
    fields = Fields(value, path, EVENT)
    return FrontEvent(
        fields.string("event_id"),
        fields.optional_string("origin_front_id"),
        fields.strings("affected_front_ids"),
        _event_kind(fields.string("event_kind"), fields.at("event_kind")),
        [decode_receipt(item, where) for item, where in _items(fields, "physical_changes")],
        fields.string("content"),
        fields.string("public_reference"),
        _actors(fields, "witness_ids"),
        fields.strings("delivered_front_ids"),
        fields.integer("turn_number"),
    )


def decode_front_state(value: JsonValue, path: str) -> FrontState:
    fields = Fields(value, path, STATE)
    return FrontState(
        fields.integer("revision"),
        [_front(item, where) for item, where in _items(fields, "fronts")],
        [_event(item, where) for item, where in _items(fields, "events")],
        [_decision(item, where) for item, where in _items(fields, "decisions")],
        fields.optional_string("scheduler_cursor"),
    )


def encode_front_state(value: FrontState) -> Wire:
    return {
        "revision": value.revision,
        "fronts": [
            {
                "front_id": front.front_id,
                "label": front.label,
                "situation": front.situation,
                "participants": list(front.participants),
                "status": front.status,
                "fact_references": list(front.fact_references),
                "beats": [
                    {
                        "beat_id": beat.beat_id,
                        "objective": beat.objective,
                        "exit_condition": beat.exit_condition,
                        "status": beat.status,
                        "evidence_event_ids": list(beat.evidence_event_ids),
                        "resolutions_elapsed": beat.resolutions_elapsed,
                        "budget_resolutions": beat.budget_resolutions,
                        "physical_conditions": [
                            encode_condition(item) for item in beat.physical_conditions
                        ],
                        "attained_conditions": [
                            encode_condition(item) for item in beat.attained_conditions
                        ],
                        "disposition_reason": beat.disposition_reason,
                        "successor_ids": list(beat.successor_ids),
                    }
                    for beat in front.beats
                ],
            }
            for front in value.fronts
        ],
        "events": [
            {
                "event_id": event.event_id,
                "origin_front_id": event.origin_front_id,
                "affected_front_ids": list(event.affected_front_ids),
                "event_kind": event.event_kind,
                "physical_changes": [encode_receipt(item) for item in event.physical_changes],
                "content": event.content,
                "public_reference": event.public_reference,
                "witness_ids": list(event.witness_ids),
                "delivered_front_ids": list(event.delivered_front_ids),
                "turn_number": event.turn_number,
            }
            for event in value.events
        ],
        "decisions": [
            {
                "decision_id": decision.decision_id,
                "front_id": decision.front_id,
                "actor_id": decision.actor_id,
                "question": decision.question,
                "depends_on": list(decision.depends_on),
                "status": decision.status,
                "resolution_event_id": decision.resolution_event_id,
                "reason": decision.reason,
            }
            for decision in value.decisions
        ],
        "scheduler_cursor": value.scheduler_cursor,
    }
