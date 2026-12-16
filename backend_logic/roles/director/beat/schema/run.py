from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.storage.files import JsonValue
from backend_logic.world.fronts.contracts import EventKind
from backend_logic.world.physical.vocabulary import DIMENSIONS, STATES

from ..contracts import MAX_SPEAKERS_PER_TURN
from .contracts import Input

# Exactly the domain EventKind members in their declared order (ref perception.py:22
# derives the enum with get_args(EventKind)); the schema enumerates them.
EVENT_KINDS: tuple[EventKind, ...] = (
    "observation",
    "audible_speech",
    "identity_claim",
    "physical_outcome",
    "scene_change",
)

_NONBLANK_PATTERN = r"[\s\S]*\S[\s\S]*"


def _strict_object(
    properties: dict[str, JsonValue], required: list[str] | None = None
) -> dict[str, JsonValue]:
    req_list: list[JsonValue] = [str(k) for k in (properties if required is None else required)]
    return {
        "type": "object",
        "properties": properties,
        "required": req_list,
        "additionalProperties": False,
    }


def _actor_map(all_speakers: list[str], *, nullable: bool = False) -> dict[str, JsonValue]:
    props: dict[str, JsonValue] = {ref: {"type": "string"} for ref in all_speakers}
    type_spec: JsonValue = ["object", "null"] if nullable else "object"
    return {
        "type": type_spec,
        "properties": props,
        "additionalProperties": False,
    }


def _physical_proposal_schema(physical_context: PhysicalContext) -> dict[str, JsonValue]:
    keys: list[JsonValue] = [entity.key for entity in physical_context.entities]
    dimensions: list[JsonValue] = [
        str(d)
        for d in sorted(
            {dim for entity in physical_context.entities for dim, _ in entity.dimensions}
        )
    ]
    text: dict[str, JsonValue] = {"type": "string", "pattern": _NONBLANK_PATTERN}
    key_schema: dict[str, JsonValue] = {"type": "string", "enum": keys} if keys else text
    dim_schema: dict[str, JsonValue] = (
        {"type": "string", "enum": dimensions} if dimensions else text
    )
    all_states: list[JsonValue] = [
        str(s) for s in sorted({str(state) for vocab in STATES.values() for state in vocab})
    ]
    reference = _strict_object({"entity_key": key_schema, "dimension": dim_schema})
    read = _strict_object(
        {
            "entity_key": key_schema,
            "dimension": dim_schema,
            "state": {"type": "string", "enum": all_states},
        }
    )
    transition = _strict_object(
        {
            "entity_key": key_schema,
            "dimension": dim_schema,
            "from_state": {"type": "string", "enum": list(all_states)},
            "to_state": {"type": "string", "enum": list(all_states)},
            "perception_event_index": {"type": "integer", "minimum": 0},
        }
    )
    reg_dims: dict[str, JsonValue] = {}
    for dim, vocab in STATES.items():
        vocab_enum: list[JsonValue] = [str(s) for s in sorted(str(item) for item in vocab)]
        reg_dims[dim] = {"type": "string", "enum": vocab_enum}
    kinds: list[JsonValue] = [str(k) for k in DIMENSIONS]
    registration = _strict_object(
        {
            "entity_key": text,
            "kind": {"type": "string", "enum": kinds},
            "scene_key": {
                "type": ["string", "null"],
                "enum": [None, physical_context.scene_key],
            },
            "scope": {
                "type": ["string", "null"],
                "enum": [physical_context.owner_front_reference],
            },
            "dimensions": _strict_object(reg_dims, []),
            "perception_event_index": {"type": "integer", "minimum": 0},
        }
    )

    def catalog_array(item: dict[str, JsonValue]) -> dict[str, JsonValue]:
        schema: dict[str, JsonValue] = {"type": "array", "items": item}
        if not keys:
            schema["maxItems"] = 0
        return schema

    body_names: list[JsonValue] = [body.actor_name for body in physical_context.bodies]
    body_updates: dict[str, JsonValue] = {
        "type": "array",
        "items": _strict_object(
            {
                "actor_ref": (
                    {"type": "string", "enum": body_names} if body_names else {"type": "string"}
                ),
                "field": {"type": "string", "enum": ["outfit", "physical_description"]},
                "before": {"type": "string"},
                "after": {"type": "string"},
                "perception_event_index": {"type": "integer", "minimum": 0},
            }
        ),
    }
    if not physical_context.bodies:
        body_updates["maxItems"] = 0

    return _strict_object(
        {
            "base_revision": {"type": "integer", "enum": [physical_context.game_revision]},
            "base_front_revision": {"type": "integer", "enum": [physical_context.front_revision]},
            "owner_front": {
                "type": ["string", "null"],
                "enum": [physical_context.owner_front_reference],
            },
            "consulted_refs": catalog_array(reference),
            "reads": catalog_array(read),
            "registrations": {"type": "array", "items": registration},
            "transitions": catalog_array(transition),
            "body_updates": body_updates,
        }
    )


def run(initial: Input) -> dict[str, JsonValue]:
    """Source `narrator._narrator_schema`, without the plugin schema extension.

    The document is closed (`additionalProperties: false` at the top level) and the
    structured admission enforces it, so a field reaches the decoder only if this
    document declares it. An extension adds a field by wrapping this run (properties
    and `required`) and removes it again in a wrapper of `beat.decode`, whose core
    refuses unknown keys (docs/design/plugin-seams.md).
    """
    all_speakers = list(initial.present_public_names)
    if any(not ref.strip() or ref in {"Player", "Narrator"} for ref in all_speakers) or len(
        set(all_speakers)
    ) != len(all_speakers):
        raise ValueError("Missing, ambiguous or reserved public actor reference")
    if initial.forced_public_speaker is not None and initial.forced_public_speaker not in [
        *all_speakers,
        "Narrator",
    ]:
        raise ValueError("Unknown forced public actor reference")

    if initial.forced_public_speaker == "Narrator":
        speakers: list[JsonValue] = ["Narrator"]
    elif initial.forced_public_speaker is not None:
        speakers = [initial.forced_public_speaker]
    else:
        speakers = list(all_speakers)

    all_speaker_refs: list[JsonValue] = list(all_speakers)
    subject_refs: list[JsonValue] = [*all_speakers, "Narrator"]
    event_kinds: list[JsonValue] = list(EVENT_KINDS)

    decision_common: dict[str, JsonValue] = {
        "actor_ref": {"type": "string", "enum": all_speaker_refs},
        "question": {"type": "string", "pattern": _NONBLANK_PATTERN},
    }
    decision_req_props: dict[str, JsonValue] = {
        **decision_common,
        "depends_on_event_indices": {"type": "array", "items": {"type": "integer", "minimum": 0}},
    }
    decision_resp_props: dict[str, JsonValue] = {
        **decision_common,
        "resolution_event_index": {"type": "integer", "minimum": 0},
    }

    properties: dict[str, JsonValue] = {
        "scene_blocking": _strict_object(
            {
                "character_zones": _actor_map(all_speakers),
                "action_location": {"type": "string"},
                "spatial_constraints": {"type": "array", "items": {"type": "string"}},
                "destination_reachable_this_beat": {"type": "boolean"},
            }
        ),
        "next_speakers": {
            "type": "array",
            "items": {"type": "string", "enum": speakers},
            "minItems": 1 if initial.forced_public_speaker else 0,
            "maxItems": MAX_SPEAKERS_PER_TURN,
        },
        "perception_events": {
            "type": "array",
            "minItems": 1,
            "maxItems": 6,
            "items": _strict_object(
                {
                    "event_kind": {"type": "string", "enum": event_kinds},
                    "subject_id": {"type": "string", "enum": subject_refs},
                    "content": {"type": "string"},
                    "witness_ids": {
                        "type": "array",
                        "items": {"type": "string", "enum": all_speaker_refs},
                    },
                }
            ),
        },
        "scene_update": {
            "type": ["object", "null"],
            "properties": {"location": {"type": "string"}, "time_of_day": {"type": "string"}},
            "additionalProperties": True,
        },
        "mood_updates": _actor_map(all_speakers, nullable=True),
        "physical_proposal": _physical_proposal_schema(initial.physical_context),
        "zone_moves": _actor_map(all_speakers, nullable=True),
        "zone_link_updates": {
            "type": ["object", "null"],
            "additionalProperties": {"type": "array", "items": {"type": "string"}},
        },
        "decision_requests": {"type": "array", "items": _strict_object(decision_req_props)},
        "decision_responses": {"type": "array", "items": _strict_object(decision_resp_props)},
        "time_skip_ticks": {"type": "integer", "minimum": 0, "maximum": 8},
        "time_skip_summary": {"type": "string"},
        "manifested_event_index": {
            "type": ["integer", "null"],
            "minimum": 0,
            "description": (
                "Index in perception_events manifesting the UPCOMING EVENT. "
                "Null for no occurrence, intention or future pressure. "
                "This binds evidence, without word overlap or list-first assumptions."
            ),
        },
    }
    required: list[JsonValue] = [
        "scene_blocking",
        "next_speakers",
        "perception_events",
        "scene_update",
        "mood_updates",
        "physical_proposal",
        "decision_requests",
        "decision_responses",
        "zone_moves",
        "zone_link_updates",
        "time_skip_ticks",
        "time_skip_summary",
    ]
    if initial.pressure_requested:
        required.append("manifested_event_index")
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }
