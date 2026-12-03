from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.fronts.contracts import EventKind
from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalKind
from backend_logic.world.physical.vocabulary import DIMENSIONS, STATES
from backend_logic.world.scene.contracts import Scene

from .contracts import (
    MAX_SPEAKERS_PER_TURN,
    DirectorBeatProposal,
    PhysicalProposal,
)

# Exactly the domain EventKind members in their declared order (ref perception.py:22
# derives the enum with get_args(EventKind)); the Director prompt and parser use them.
EVENT_KINDS: tuple[EventKind, ...] = (
    "observation",
    "audible_speech",
    "identity_claim",
    "physical_outcome",
    "scene_change",
)

REQUIRED_DIMENSIONS_BY_KIND: dict[PhysicalKind, frozenset[PhysicalDimension]] = {
    "actor": frozenset({"vitality"}),
    "passage": frozenset(),
    "container": frozenset({"aperture"}),
    "object": frozenset({"integrity"}),
    "structure": frozenset({"integrity"}),
}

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


def build_narrator_schema(
    present_public_names: list[str],
    *,
    forced_public_speaker: str | None,
    physical_context: PhysicalContext,
    extra_properties: dict[str, JsonValue] | None = None,
    extra_required: tuple[str, ...] = (),
) -> dict[str, JsonValue]:
    all_speakers = list(present_public_names)
    if any(not ref.strip() or ref in {"Player", "Narrator"} for ref in all_speakers) or len(
        set(all_speakers)
    ) != len(all_speakers):
        raise ValueError("Missing, ambiguous or reserved public actor reference")
    if forced_public_speaker is not None and forced_public_speaker not in [
        *all_speakers,
        "Narrator",
    ]:
        raise ValueError("Unknown forced public actor reference")

    if forced_public_speaker == "Narrator":
        speakers: list[JsonValue] = ["Narrator"]
    elif forced_public_speaker is not None:
        speakers = [forced_public_speaker]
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
            "minItems": 1 if forced_public_speaker else 0,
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
        "physical_proposal": _physical_proposal_schema(physical_context),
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
    if extra_properties:
        if (properties.keys() | {"blocking", "return_control"}) & extra_properties.keys():
            raise ValueError("Plugin schema cannot shadow core Director fields")
        properties.update(extra_properties)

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
        *extra_required,
    ]
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def validate_physical_proposal_shape(
    proposal: DirectorBeatProposal, physical_context: PhysicalContext
) -> None:
    physical: PhysicalProposal = proposal.physical_proposal
    if (
        physical.base_revision != physical_context.game_revision
        or physical.base_front_revision != physical_context.front_revision
        or physical.owner_front != physical_context.owner_front_reference
    ):
        raise ValueError("Physical proposal revision or owner mismatch")
    events = proposal.perception_events
    for reg in physical.registrations:
        if not reg.entity_key.strip():
            raise ValueError("Physical registration requires nonblank entity key")
        dims = set(reg.dimensions)
        if (
            not dims
            or dims - DIMENSIONS[reg.kind]
            or not REQUIRED_DIMENSIONS_BY_KIND[reg.kind] <= dims
        ):
            raise ValueError("Physical registration has invalid kind/dimensions")
        if reg.scope != physical_context.owner_front_reference:
            raise ValueError("Physical registration has invalid scope")
        if (reg.kind == "actor" and reg.scene_key is not None) or (
            reg.kind != "actor" and reg.scene_key != physical_context.scene_key
        ):
            raise ValueError("Physical registration has invalid scene ownership")
        if not 0 <= reg.perception_event_index < len(events):
            raise ValueError("Invalid physical event occurrence")
        if events[reg.perception_event_index].kind not in {
            "physical_outcome",
            "scene_change",
        }:
            raise ValueError("Physical change requires its typed event occurrence")
    for trans in physical.transitions:
        if not 0 <= trans.perception_event_index < len(events):
            raise ValueError("Invalid physical event occurrence")
        if events[trans.perception_event_index].kind != "physical_outcome":
            raise ValueError("Physical change requires its typed event occurrence")
    for body in physical.body_updates:
        if not 0 <= body.perception_event_index < len(events):
            raise ValueError("Invalid physical event occurrence")
        if events[body.perception_event_index].kind != "physical_outcome":
            raise ValueError("Physical change requires its typed event occurrence")


def validate_canonical_proposal(
    proposal: DirectorBeatProposal,
    characters: dict[ActorId, Character],
    scene: Scene,
    physical_context: PhysicalContext,
    *,
    pressure_requested: bool,
) -> None:
    present = {cid for cid in characters if cid in scene.present_characters}
    for speaker in proposal.next_speakers:
        if speaker != "Narrator" and speaker not in present:
            raise ValueError("Invalid canonical Director actor reference at next_speakers")
    events = proposal.perception_events
    for event in events:
        if event.subject != "Narrator" and event.subject not in present:
            raise ValueError(
                "Invalid canonical Director actor reference at perception_events.subject"
            )
        for witness in event.witnesses:
            if witness not in present:
                raise ValueError("Invalid canonical Director actor reference at witness_ids")
    for mapping in (proposal.mood_updates, proposal.zone_moves, proposal.blocking):
        if mapping is not None:
            for actor_id in mapping:
                if actor_id not in present:
                    raise ValueError("Invalid canonical Director actor reference")
    seen_req: set[tuple[ActorId, str]] = set()
    for req in proposal.decision_requests:
        if req.actor_ref not in present or not req.question.strip():
            raise ValueError("Invalid decision actor reference or question")
        identity = (req.actor_ref, req.question)
        if identity in seen_req:
            raise ValueError("Duplicate decision actor/question")
        seen_req.add(identity)
        if len(req.depends_on_event_indices) != len(set(req.depends_on_event_indices)) or any(
            not 0 <= idx < len(events) for idx in req.depends_on_event_indices
        ):
            raise ValueError("Invalid decision event occurrence")
    seen_resp: set[tuple[ActorId, str]] = set()
    for resp in proposal.decision_responses:
        if resp.actor_ref not in present or not resp.question.strip():
            raise ValueError("Invalid decision actor reference or question")
        identity = (resp.actor_ref, resp.question)
        if identity in seen_resp:
            raise ValueError("Duplicate decision actor/question")
        seen_resp.add(identity)
        if not 0 <= resp.resolution_event_index < len(events):
            raise ValueError("Invalid decision event occurrence")
        ev = events[resp.resolution_event_index]
        if ev.subject != resp.actor_ref or ev.kind not in {
            "physical_outcome",
            "audible_speech",
            "observation",
        }:
            raise ValueError("Decision response requires its actor's typed event occurrence")
    validate_physical_proposal_shape(proposal, physical_context)
    if (
        pressure_requested
        and proposal.manifested_event_index is not None
        and not 0 <= proposal.manifested_event_index < len(events)
    ):
        raise ValueError("Invalid manifested event reference")
