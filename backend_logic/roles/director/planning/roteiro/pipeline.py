import copy
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Self, cast
from uuid import uuid4

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.structured.value.contracts import Input as ValueInput
from backend_logic.llm.structured.value.run import run as validate_value
from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.direction.contracts import Act, Direction
from backend_logic.world.fronts.contracts import (
    FrontBeat,
    FrontState,
    FrontStatus,
    NarrativeFront,
)
from backend_logic.world.fronts.physical.validate.contracts import Input as PhysicalValidateInput
from backend_logic.world.fronts.physical.validate.run import run as validate_front_physical
from backend_logic.world.fronts.validate.contracts import Input as FrontValidateInput
from backend_logic.world.fronts.validate.run import run as validate_front_state
from backend_logic.world.physical.contracts import (
    ActorEntity,
    ContainerEntity,
    DurableState,
    ObjectEntity,
    PassageEntity,
    PhysicalDimension,
    PhysicalEntity,
    PhysicalState,
)
from backend_logic.world.physical.receipts import PhysicalCondition
from backend_logic.world.physical.vocabulary import STATES

from .container import Container, Stage
from .contracts import (
    AGENT_COMPILE,
    AGENT_EVENT,
    AGENT_REPLAN,
    SCHEMA_NAME,
    DecisionAction,
    Input,
    Output,
    RoteiroDecisionSink,
)

type PlannerMode = Literal["compile", "maintain", "event", "deadline"]

_DEFAULT_CONTEXT_MAX = 32768
_ROTEIRO_OUTPUT_TOKENS = TokenCount(4096)
_OPERATION_NAMES = (
    "create",
    "update",
    "reassign",
    "suspend",
    "resume",
    "close",
    "complete",
    "abandon",
    "replace",
    "redistribute",
    "decision_dispositions",
)


def due_act_event(state: SessionState) -> str | None:
    """Offer the due pressure without changing clocks, acts, fronts or evidence."""
    direction = state.direction
    if direction is None or not 0 <= direction.act_index < len(direction.acts):
        return None
    act = direction.acts[direction.act_index]
    if act.duration_ticks <= 0:
        return None
    if state.narrative_tick - direction.act_started_tick < act.duration_ticks:
        return None
    return act.world_event.strip() or None


def _canonical_fact_references(durable_state: DurableState) -> frozenset[str]:
    return frozenset(
        f"{entity.entity_id}.{dim}"
        for entity in durable_state.physical_entities.values()
        for dim in entity.dimensions
    )


def _unique_map[T: str](pairs: list[tuple[str, T]], subject: str) -> dict[str, T]:
    result: dict[str, T] = {}
    for reference, identity in pairs:
        if not reference.strip() or reference in result:
            raise ValueError(f"Missing or ambiguous public {subject}")
        result[reference] = identity
    return result


def _lookup[K: str, V: str](mapping: dict[K, V], ref: K, subject: str) -> V:
    if ref not in mapping:
        raise ValueError(f"Unknown public {subject}: {ref}")
    return mapping[ref]


def _pending(front: NarrativeFront) -> FrontBeat | None:
    beats = [beat for beat in front.beats if beat.status in {"active", "suspended"}]
    if len(beats) > 1:
        raise ValueError("Multiple pending beats")
    return beats[0] if beats else None


def _entity_dimensions_map(entity: PhysicalEntity) -> dict[PhysicalDimension, PhysicalState]:
    result: dict[PhysicalDimension, PhysicalState] = {}
    if isinstance(entity, ActorEntity):
        result["vitality"] = entity.dimensions["vitality"].state
    elif isinstance(entity, PassageEntity):
        if "aperture" in entity.dimensions:
            result["aperture"] = entity.dimensions["aperture"].state
        if "security" in entity.dimensions:
            result["security"] = entity.dimensions["security"].state
        if "integrity" in entity.dimensions:
            result["integrity"] = entity.dimensions["integrity"].state
        if "traversability" in entity.dimensions:
            result["traversability"] = entity.dimensions["traversability"].state
    elif isinstance(entity, ContainerEntity):
        result["aperture"] = entity.dimensions["aperture"].state
        if "security" in entity.dimensions:
            result["security"] = entity.dimensions["security"].state
        if "integrity" in entity.dimensions:
            result["integrity"] = entity.dimensions["integrity"].state
    elif isinstance(entity, ObjectEntity):
        result["integrity"] = entity.dimensions["integrity"].state
        if "resource" in entity.dimensions:
            result["resource"] = entity.dimensions["resource"].state
    else:
        result["integrity"] = entity.dimensions["integrity"].state
    return result


def _unsatisfied_physical_conditions(
    beat: FrontBeat, durable_state: DurableState
) -> list[PhysicalCondition]:
    entities = {entity.key: entity for entity in durable_state.physical_entities.values()}
    missing: list[PhysicalCondition] = []
    for goal in beat.physical_conditions:
        if goal.mode == "attained":
            satisfied = goal in beat.attained_conditions
        else:
            entity = entities.get(goal.entity_key)
            satisfied = (
                entity is not None
                and _entity_dimensions_map(entity).get(goal.dimension) == goal.state
            )
        if not satisfied:
            missing.append(goal)
    return missing


def _validate_front_presence(front_state: FrontState, present_ids: set[str]) -> None:
    for front in front_state.fronts:
        if front.status != "closed" and not set(front.participants) <= present_ids:
            raise ValueError("Unavailable actor retains a narrative front assignment")
    for decision in front_state.decisions:
        if decision.status == "pending" and decision.actor_id not in present_ids:
            raise ValueError("Unavailable actor retains a pending decision")


def _suspend_front(front_state: FrontState, front_id: str) -> None:
    matches = [front for front in front_state.fronts if front.front_id == front_id]
    if len(matches) != 1:
        raise ValueError("Unknown front")
    front = matches[0]
    if front.status != "active":
        raise ValueError("Only an active front can be suspended")
    front.status = "suspended"
    for beat in front.beats:
        if beat.status == "active":
            beat.status = "suspended"


def _resume_front(front_state: FrontState, front_id: str) -> None:
    matches = [front for front in front_state.fronts if front.front_id == front_id]
    if len(matches) != 1:
        raise ValueError("Unknown front")
    front = matches[0]
    if front.status != "suspended" or not front.participants:
        raise ValueError("Resuming requires a suspended front with participants")
    front.status = "active"
    for beat in front.beats:
        if beat.status == "suspended":
            beat.status = "active"


def _reassign_participant(
    front_state: FrontState,
    *,
    character_id: ActorId,
    source_id: str | None,
    destination_id: str | None,
) -> None:
    owners = [
        front.front_id
        for front in front_state.fronts
        if front.status != "closed" and character_id in front.participants
    ]
    if owners != ([] if source_id is None else [source_id]):
        raise ValueError("Participant assignment precondition failed")
    destination: NarrativeFront | None = None
    if destination_id is not None:
        matches = [front for front in front_state.fronts if front.front_id == destination_id]
        if len(matches) != 1:
            raise ValueError("Unknown front")
        destination = matches[0]
        if destination.status == "closed":
            raise ValueError("Cannot join a closed front")
    if source_id is not None:
        source = next(front for front in front_state.fronts if front.front_id == source_id)
        source.participants.remove(character_id)
        if not source.participants and source.status == "active":
            _suspend_front(front_state, source_id)
    if destination is not None:
        destination.participants.append(character_id)


@dataclass(frozen=True, repr=False)
class _FrontPlannerContext:
    session_revision: int
    front_revision: int
    front_refs: dict[str, str]
    actor_refs: dict[str, ActorId]
    event_refs: dict[str, str]
    fact_refs: dict[str, str]
    snapshot: FrontState
    physical_snapshot: DurableState


def _capture_context(state: SessionState) -> _FrontPlannerContext:
    validate_front_state(
        FrontValidateInput(
            state.front_state,
            frozenset(state.characters),
            _canonical_fact_references(state.durable_state),
        )
    )
    validate_front_physical(PhysicalValidateInput(state.front_state, state.durable_state))
    entities = list(state.durable_state.physical_entities.values())
    return _FrontPlannerContext(
        session_revision=state.revision,
        front_revision=state.front_state.revision,
        front_refs=_unique_map([(f.label, f.front_id) for f in state.front_state.fronts], "front"),
        actor_refs=_unique_map(
            [(c.mind.name, cid) for cid, c in state.characters.items()], "actor"
        ),
        event_refs=_unique_map(
            [(e.public_reference, e.event_id) for e in state.front_state.events], "event"
        ),
        fact_refs=_unique_map(
            [(f"{e.key}.{dim}", f"{e.entity_id}.{dim}") for e in entities for dim in e.dimensions],
            "fact",
        ),
        snapshot=copy.deepcopy(state.front_state),
        physical_snapshot=copy.deepcopy(state.durable_state),
    )


def _schema_object(properties: dict[str, JsonValue]) -> dict[str, JsonValue]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _schema_array(items: JsonValue) -> dict[str, JsonValue]:
    return {"type": "array", "items": items}


def _schema_string(description: str = "") -> dict[str, JsonValue]:
    return {
        "type": "string",
        "minLength": 1,
        "pattern": r"[\s\S]*\S[\s\S]*",
        "description": description,
    }


def _schema_nullable(schema: dict[str, JsonValue]) -> dict[str, JsonValue]:
    base_type = schema["type"]
    assert isinstance(base_type, str)
    result: dict[str, JsonValue] = {**schema, "type": [base_type, "null"]}
    if "enum" in schema and isinstance(schema["enum"], list):
        result["enum"] = [*schema["enum"], None]
    return result


def _catalog_string(references: Sequence[str], description: str) -> dict[str, JsonValue]:
    schema = _schema_string(description)
    if references:
        schema["enum"] = list(references)
    return schema


def _catalog_array(references: list[str], description: str) -> dict[str, JsonValue]:
    schema = _schema_array(_catalog_string(references, description))
    if not references:
        schema["maxItems"] = 0
    return schema


def _text_schema(description: str, *, nonempty: bool = True) -> dict[str, JsonValue]:
    schema: dict[str, JsonValue] = {"type": "string", "description": description}
    if nonempty:
        schema.update({"minLength": 1, "pattern": r"[\s\S]*\S[\s\S]*"})
    return schema


def _acts_schema(*, required: bool = False) -> dict[str, JsonValue]:
    properties: dict[str, JsonValue] = {
        "summary": _text_schema("Situation and objective of this global act, not anyone's choice."),
        "exit_condition": _text_schema("Observable condition that would complete this act."),
        "duration_ticks": {
            "type": "integer",
            "minimum": 0,
            "maximum": 12,
            "description": "Global world-time ticks before pressure; 0 disables the deadline.",
        },
        "world_event": _text_schema(
            "Concrete external pressure offered at the deadline, not an already accepted event. "
            "Must be nonempty when duration_ticks is positive; never script actor choices.",
            nonempty=False,
        ),
    }
    return {
        "type": "array",
        "minItems": 1 if required else 0,
        "maxItems": 5,
        "description": "Ordered new acts only; never repeat the retained completed/current prefix.",
        "items": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


def _build_roteiro_schema(
    ctx: _FrontPlannerContext,
    *,
    mode: PlannerMode,
) -> dict[str, JsonValue]:
    front = _catalog_string(
        list(ctx.front_refs), "An exact public front label in the input catalog."
    )
    destination = _schema_string("A catalog front label or a new label declared in this batch.")
    actor = _catalog_string(
        list(ctx.actor_refs), "An exact canonical character name, uniformly for every actor."
    )
    evidence = _catalog_array(
        list(ctx.event_refs), "An exact accepted event public_reference, never a future plan."
    )
    facts = _catalog_array(
        list(ctx.fact_refs), "Registered public entity key.dimension from the catalog."
    )
    entities = list(ctx.physical_snapshot.physical_entities.values())
    dimensions = sorted(
        {
            cast(PhysicalDimension, dim)
            for entity in entities
            for dim in entity.dimensions
            if dim in STATES
        }
    )
    states = sorted({state for dim in dimensions for state in STATES[dim]})
    physical = _schema_object(
        {
            "entity_key": _catalog_string(
                [entity.key for entity in entities],
                "Public registered entity key, never its internal identity.",
            ),
            "dimension": (
                {"type": "string", "enum": list(dimensions)}
                if dimensions
                else _schema_string("A registered entity dimension.")
            ),
            "state": _catalog_string(
                states, "A supported value for the selected entity dimension."
            ),
            "mode": {
                "type": "string",
                "enum": ["current", "attained"],
                "description": (
                    "current: must hold now. attained: requires accepted historical attainment."
                ),
            },
        }
    )
    physical_conditions = _schema_array(physical)
    if not entities or not dimensions:
        physical_conditions["maxItems"] = 0
    beat = _schema_object(
        {
            "objective": _schema_string(
                "Local situation to develop, never an actor's prescribed choice."
            ),
            "exit_condition": _schema_string(
                "Required observable condition, not an already achieved fact."
            ),
            "budget_resolutions": {
                "type": "integer",
                "minimum": 1,
                "maximum": 20,
                "description": "Local resolutions only; spending this budget is not success.",
            },
            "physical_conditions": physical_conditions,
        }
    )
    new_front = _schema_object(
        {
            "label": _schema_string(
                "Unique public narrative label; independent of physical zones."
            ),
            "situation": _schema_string(),
            "status": {"type": "string", "enum": ["active", "suspended"]},
            "fact_refs": facts,
        }
    )
    new_front_props = cast(dict[str, JsonValue], new_front["properties"])
    create_props: dict[str, JsonValue] = {
        **new_front_props,
        "participants": _schema_array(actor),
        "beat": _schema_nullable(beat),
    }
    if not ctx.actor_refs:
        participants_schema = cast(dict[str, JsonValue], create_props["participants"])
        participants_schema["maxItems"] = 0
    create = _schema_object(create_props)
    disposition = _schema_object(
        {
            "front": front,
            "kind": {"type": "string", "enum": ["move", "completed", "abandoned", "replaced"]},
            "destination": _schema_nullable(destination),
            "reason": _schema_string(),
            "evidence_refs": evidence,
            "successor_fronts": _schema_array(destination),
        }
    )
    operations_props: dict[str, JsonValue] = {
        "create": _schema_array(create),
        "update": _schema_array(
            _schema_object(
                {
                    "front": front,
                    "label": _schema_nullable(_schema_string()),
                    "situation": _schema_nullable(_schema_string()),
                    "fact_refs": _schema_nullable(facts),
                }
            )
        ),
        "reassign": _schema_array(
            _schema_object(
                {
                    "actor": actor,
                    "source": _schema_nullable(front) if ctx.front_refs else {"type": "null"},
                    "destination": _schema_nullable(destination),
                }
            )
        ),
        "suspend": _schema_array(_schema_object({"front": front})),
        "resume": _schema_array(_schema_object({"front": front})),
        "close": _schema_array(_schema_object({"front": front, "reason": _schema_string()})),
        "complete": _schema_array(
            _schema_object({"front": front, "reason": _schema_string(), "evidence_refs": evidence})
        ),
        "abandon": _schema_array(_schema_object({"front": front, "reason": _schema_string()})),
        "replace": _schema_array(
            _schema_object({"front": destination, "reason": _schema_string(), "beat": beat})
        ),
        "redistribute": _schema_array(
            _schema_object(
                {
                    "sources": _schema_array(front),
                    "destinations": _schema_array(new_front),
                    "participant_destinations": _schema_array(
                        _schema_object(
                            {"actor": actor, "destination": _schema_nullable(destination)}
                        )
                    ),
                    "beat_dispositions": _schema_array(disposition),
                    "new_beats": _schema_array(
                        _schema_object({"front": destination, "beat": beat})
                    ),
                }
            )
        ),
        "decision_dispositions": _schema_array(
            _schema_object(
                {
                    "front": front,
                    "actor": actor,
                    "question": _schema_string(),
                    "kind": {"type": "string", "enum": ["invalidate", "move"]},
                    "destination": _schema_nullable(destination),
                    "reason": _schema_string(),
                }
            )
        ),
    }
    if not ctx.front_refs:
        for name in (
            "update",
            "suspend",
            "resume",
            "close",
            "complete",
            "abandon",
            "redistribute",
            "decision_dispositions",
        ):
            op_schema = cast(dict[str, JsonValue], operations_props[name])
            op_schema["maxItems"] = 0
    if not ctx.actor_refs:
        for name in ("reassign", "decision_dispositions"):
            op_schema = cast(dict[str, JsonValue], operations_props[name])
            op_schema["maxItems"] = 0
    operations = _schema_object(operations_props)

    plan_properties: dict[str, JsonValue] = {
        "premise": _text_schema(
            "Private story direction; preserve the existing premise except for event rewrite."
        ),
        "acts": _acts_schema(required=mode in {"compile", "event"}),
    }
    plan: dict[str, JsonValue] = {
        "type": "object" if mode in {"compile", "event"} else ["object", "null"],
        "description": (
            "compile: initial acts. event: replace unplayed acts, preserving completed history. "
            "maintain/deadline: null preserves all acts; otherwise replace acts AFTER the current "
            "one while retaining its premise and clock. An empty acts array adds no future."
        ),
        "properties": plan_properties,
        "required": list(plan_properties),
        "additionalProperties": False,
    }
    act_completed_schema: dict[str, JsonValue] = {
        "type": "boolean",
        "description": (
            "true: accepted events satisfy the current global act's exit condition. "
            "false: no such completion is asserted. One front completing or spending its "
            "budget does not establish global act completion."
        ),
    }
    act_evidence_schema: dict[str, JsonValue] = {
        **_catalog_array(list(ctx.event_refs), "Exact accepted event public_reference."),
        "description": (
            "Accepted events supporting semantic act completion. Never future instructions "
            "or fabricated events. Use [] when act_completed is false. A code-owned "
            "deadline has separate caller-proven evidence in accepted_deadline_reference."
        ),
    }
    if mode in {"compile", "event"}:
        act_completed_schema["const"] = False
        act_evidence_schema["maxItems"] = 0

    return _schema_object(
        {
            "expected_front_revision": {
                "type": "integer",
                "const": ctx.front_revision,
                "description": "Exact input organization revision.",
            },
            "operations": operations,
            "global_plan": plan,
            "act_completed": act_completed_schema,
            "act_evidence_refs": act_evidence_schema,
        }
    )


def _public_global_plan(direction: Direction) -> dict[str, object]:
    return {
        "premise": direction.premise,
        "current_act_number": (
            direction.act_index + 1 if direction.act_index < len(direction.acts) else None
        ),
        "acts": [
            {
                "summary": act.summary,
                "exit_condition": act.exit_condition,
                "duration_ticks": act.duration_ticks,
                "world_event": act.world_event,
            }
            for act in direction.acts
        ],
    }


def _trim_history(
    records: list[HistoryRecord], context_max: int, reserved_tokens: int
) -> list[HistoryRecord]:
    budget = int(context_max * 0.7) - reserved_tokens
    if budget <= 0 or not records:
        return []
    selected: list[HistoryRecord] = []
    used = 0
    for rec in reversed(records):
        cost = len(rec.content) // 4
        if selected and used + cost > budget:
            break
        selected.append(rec)
        used += cost
    selected.reverse()
    return selected


def _build_roteiro_messages(
    state: SessionState,
    *,
    mode: PlannerMode,
    context: _FrontPlannerContext,
    reason: str = "",
    event: str = "",
    context_max: int = _DEFAULT_CONTEXT_MAX,
    deadline_event_ref: str | None = None,
) -> tuple[Message, Message]:
    actors = {cid: name for name, cid in context.actor_refs.items()}
    labels = {fid: label for label, fid in context.front_refs.items()}
    references = {eid: ref for ref, eid in context.event_refs.items()}

    catalog = []
    for f in context.snapshot.fronts:
        pending = _pending(f)
        catalog.append(
            {
                "label": f.label,
                "situation": f.situation,
                "status": f.status,
                "participants": [actors[cid] for cid in f.participants],
                "fact_refs": [
                    ref
                    for ref, internal in context.fact_refs.items()
                    if internal in f.fact_references
                ],
                "beat": (
                    None
                    if pending is None
                    else {
                        "objective": pending.objective,
                        "exit_condition": pending.exit_condition,
                        "status": pending.status,
                        "resolutions_elapsed": pending.resolutions_elapsed,
                        "budget_resolutions": pending.budget_resolutions,
                        "evidence_refs": [references[eid] for eid in pending.evidence_event_ids],
                        "physical_conditions": [
                            {
                                "entity_key": goal.entity_key,
                                "dimension": goal.dimension,
                                "state": goal.state,
                                "mode": goal.mode,
                            }
                            for goal in pending.physical_conditions
                        ],
                        "attained_conditions": [
                            {
                                "entity_key": goal.entity_key,
                                "dimension": goal.dimension,
                                "state": goal.state,
                                "mode": goal.mode,
                            }
                            for goal in pending.attained_conditions
                        ],
                    }
                ),
            }
        )

    global_direction = _public_global_plan(state.direction) if state.direction is not None else None
    global_tokens = len(json.dumps(global_direction)) // 4

    payload: dict[str, object] = {
        "expected_front_revision": context.front_revision,
        "characters": list(context.actor_refs),
        "scene": {
            "location": state.scene.location,
            "time_of_day": state.scene.time_of_day,
            "physical_facts": state.scene.physical_facts,
            "present": [
                actors[cid] for cid in state.characters if cid in state.scene.present_characters
            ],
            "zones": {zone: list(audible) for zone, audible in state.scene.zones.items()},
            "positions": {
                actors[cid]: zone for cid, zone in state.scene.positions.items() if cid in actors
            },
        },
        "story_summary": state.story_summary,
        "world_directives": state.narrator_directives,
        "fronts": catalog,
        "accepted_events": [
            {
                "reference": e.public_reference,
                "content": e.content,
                "origin": labels.get(e.origin_front_id) if e.origin_front_id else None,
                "affected_fronts": [labels[fid] for fid in e.affected_front_ids],
            }
            for e in context.snapshot.events
        ],
        "registered_physical_state": [
            {"key": e.key, "dimensions": _entity_dimensions_map(e)}
            for e in context.physical_snapshot.physical_entities.values()
        ],
        "pending_decisions": [
            {
                "front": labels[d.front_id] if d.front_id is not None else None,
                "actor": actors[d.actor_id],
                "question": d.question,
            }
            for d in context.snapshot.decisions
            if d.status == "pending"
        ],
        "reason": reason,
        "future_event_instruction": event,
    }

    history = [
        record
        for item in state.history.inputs
        for record in item.records
        if record.content_type in {"speech", "action", "narration"}
    ]
    reserved_tokens = 4096 + global_tokens + 512
    base_tokens = len(json.dumps(payload, ensure_ascii=False)) // 4
    trimmed = _trim_history(history, context_max, reserved_tokens + base_tokens)
    observable = []
    for record in trimmed:
        if record.speaker == "Narrator":
            speaker = "Narrator"
        else:
            speaker = _lookup(actors, record.speaker, "history actor")
        observable.append(
            {
                "speaker": speaker,
                "kind": "attempt" if record.content_type == "action" else record.content_type,
                "content": record.content,
                "audience": (
                    None
                    if record.audience is None
                    else [_lookup(actors, cid, "history audience actor") for cid in record.audience]
                ),
            }
        )
    payload["observable_history"] = observable
    payload["planning_mode"] = mode
    payload["global_direction"] = global_direction
    payload["accepted_deadline_reference"] = deadline_event_ref

    system_content = (
        "You privately organize narrative fronts for the Director. Characters and readers "
        "never receive this plan. Preserve unrelated fronts and stable associations; "
        "return empty operation arrays when no change is needed. Fronts are interactions, "
        "not zones: hearing another conversation never assigns its listener. No actor "
        "must speak to satisfy membership. Plan situations, never anyone's decisions. "
        "Refer uniformly to exact character names, front labels, registered entity keys "
        "and accepted event references. Physical conditions bind only to the "
        "registered_physical_state catalog, including its dimensions and state values. "
        "Scene physical_facts are narrative context, not registration authority. "
        "An empty registered_physical_state requires physical_conditions:[] in every "
        "beat; do not invent or register entities, dimensions or states in a plan. "
        "A future instruction, attempted action, timeout "
        "or budget is not accepted success. Completion requires accepted affecting "
        "evidence and satisfied physical conditions; semantic evidence selection is your "
        "responsibility. You cannot create events or historical attainment. Splits and "
        "merges explicitly map every participant and pending beat: move one unchanged "
        "or disposition it, never combine coverage. A replacement successor begins with "
        "no attainment. Explicitly invalidate or move pending decisions when their actor "
        "leaves or their front closes; suspension preserves them. All "
        "existing references bind to the input catalog, even when renaming."
    )
    system_content += (
        " You also maintain one private global premise and act skeleton. Plan present situations "
        "and new external pressures rather than exposition or anyone's decisions. Preserve "
        "independent local progress. Deadlines advance once per accepted temporal consequence, "
        "never once per front or call. Local budget exhaustion may justify explicit abandonment "
        "or replacement, never success. Return global_plan:null for ordinary local maintenance."
    )
    if mode == "compile":
        system_content += (
            " Compile the initial global acts. Represent ongoing interactions evidenced by the "
            "scene and observable history as local fronts, creating any that are absent from the "
            "input catalog. An empty front catalog is not evidence that no interaction is "
            "underway. Characters without a current interaction may remain unassigned. A front "
            "may have no beat; do not invent a group to give every character stage time. "
            "No act has completed yet."
        )
    elif mode == "event":
        system_content += (
            " The future_event_instruction is binding future-world direction, taking precedence "
            "over incompatible unplayed plans. Preserve confirmed history and completed acts. "
            "The first concrete manifestation on the specified target belongs in the next "
            "resolution's local situation, not a rumor or mere anticipation. Carry any specified "
            "progression, duration or repetition through replacement future acts and situations. "
            "Explicitly disposition incompatible pending beats/decisions; preserve compatible "
            "fronts. The requested event has NOT happened and cannot serve as accepted evidence. "
            "Return only replacement unplayed acts, not the completed prefix."
        )
    elif mode == "deadline":
        system_content += (
            " The Runner has admitted the deadline manifestation in accepted_deadline_reference. "
            "Code owns this one advance; act_completed "
            "cannot advance a second time. Preserve current/completed acts, optionally supply NEW "
            "future acts after the current one. If no future is added, an exhausted clock stops."
        )
    else:
        system_content += (
            " Preserve current/completed acts. If a future rewrite is needed, return only acts "
            "AFTER the current one and preserve the premise; never restate retained acts. "
            "Assert act_completed only with accepted event evidence of its global exit condition."
        )

    return (
        Message("system", system_content),
        Message("user", json.dumps(payload, ensure_ascii=False)),
    )


def _validate_acts(raw: object) -> list[Act]:
    if not isinstance(raw, list):
        raise ValueError("Acts must be a list")
    acts: list[Act] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Act entry must be an object")
        duration = item.get("duration_ticks")
        world_event = item.get("world_event")
        summary = item.get("summary")
        exit_condition = item.get("exit_condition")
        if (
            type(duration) is not int
            or not isinstance(world_event, str)
            or not isinstance(summary, str)
            or not isinstance(exit_condition, str)
        ):
            raise ValueError("Invalid act fields")
        if duration > 0 and not world_event.strip():
            raise ValueError("An act deadline requires a concrete world event")
        acts.append(
            Act(
                act_id=uuid4().hex,
                summary=summary.strip(),
                exit_condition=exit_condition.strip(),
                duration_ticks=duration,
                world_event=world_event.strip(),
            )
        )
    return acts


def _beat_from_spec(spec: dict[str, JsonValue], front: NarrativeFront) -> FrontBeat:
    raw_conditions = cast(list[dict[str, JsonValue]], spec["physical_conditions"])
    conditions = [
        PhysicalCondition(
            entity_key=cast(str, item["entity_key"]),
            dimension=cast(PhysicalDimension, item["dimension"]),
            state=cast(PhysicalState, item["state"]),
            mode=cast(Literal["current", "attained"], item["mode"]),
        )
        for item in raw_conditions
    ]
    return FrontBeat(
        beat_id=uuid4().hex,
        objective=cast(str, spec["objective"]),
        exit_condition=cast(str, spec["exit_condition"]),
        status="suspended" if front.status == "suspended" else "active",
        evidence_event_ids=[],
        resolutions_elapsed=0,
        budget_resolutions=cast(int, spec["budget_resolutions"]),
        physical_conditions=conditions,
        attained_conditions=[],
        disposition_reason="",
        successor_ids=[],
    )


def _apply_front_operations(
    state: SessionState,
    expected_front_revision: int,
    operations: dict[str, JsonValue],
    context: _FrontPlannerContext,
) -> FrontState:
    if (
        state.revision != context.session_revision
        or state.front_state != context.snapshot
        or state.durable_state != context.physical_snapshot
        or {c.mind.name: cid for cid, c in state.characters.items()} != context.actor_refs
    ):
        raise ValueError("Stale front planner context")
    if type(expected_front_revision) is not int or expected_front_revision < 0:
        raise ValueError("Invalid expected front revision")
    if expected_front_revision != state.front_state.revision:
        raise ValueError("Stale front proposal")

    if all(not operations.get(name) for name in _OPERATION_NAMES):
        return copy.deepcopy(context.snapshot)

    draft = copy.deepcopy(context.snapshot)
    by_id = {f.front_id: f for f in draft.fronts}
    refs = dict(context.front_refs)
    reserved_labels = set(refs)
    touched: set[tuple[str, str]] = set()

    def front(ref: str, *, existing: bool = True) -> NarrativeFront:
        identity = _lookup(context.front_refs if existing else refs, ref, "front")
        return by_id[identity]

    def claim(f: NarrativeFront, domain: str) -> None:
        key = (f.front_id, domain)
        if key in touched or (f.front_id, "redistribute") in touched:
            raise ValueError("Contradictory lifecycle operations")
        if f.status == "closed":
            raise ValueError("Cannot mutate a closed front")
        touched.add(key)

    def new_front(spec: dict[str, JsonValue]) -> NarrativeFront:
        label = cast(str, spec["label"])
        if label in reserved_labels:
            raise ValueError("Duplicate public front label")
        f = NarrativeFront(
            front_id=uuid4().hex,
            label=label,
            situation=cast(str, spec["situation"]),
            participants=[],
            status=cast(FrontStatus, spec["status"]),
            fact_references=[
                _lookup(context.fact_refs, r, "fact") for r in cast(list[str], spec["fact_refs"])
            ],
            beats=[],
        )
        refs[label] = f.front_id
        reserved_labels.add(label)
        by_id[f.front_id] = f
        draft.fronts.append(f)
        return f

    def disposition(f: NarrativeFront, kind: str, reason: str, evidence: list[str]) -> FrontBeat:
        pending = _pending(f)
        if pending is None:
            raise ValueError("Disposition requires a pending beat")
        if kind != "completed" and evidence:
            raise ValueError("Only completion can add accepted evidence")
        if kind == "completed":
            if _unsatisfied_physical_conditions(pending, state.durable_state):
                raise ValueError("Unsatisfied physical completion conditions")
            ids = [_lookup(context.event_refs, ref, "event") for ref in evidence]
            if not ids or len(ids) != len(set(ids)):
                raise ValueError("Completion requires unique accepted evidence")
            for eid in ids:
                accepted = next(e for e in context.snapshot.events if e.event_id == eid)
                if f.front_id not in accepted.affected_front_ids:
                    raise ValueError("Completion evidence does not affect this front")
            combined: list[str] = []
            for eid in pending.evidence_event_ids + ids:
                if eid not in combined:
                    combined.append(eid)
            pending.evidence_event_ids = combined
            pending.status = "completed"
        elif kind == "abandoned":
            pending.status = "abandoned"
        elif kind == "replaced":
            pending.status = "replaced"
        else:
            raise ValueError("Invalid beat disposition")
        pending.disposition_reason = reason
        return pending

    for item in cast(list[dict[str, JsonValue]], operations["create"]):
        f = new_front(item)
        f.participants = [
            _lookup(context.actor_refs, name, "actor")
            for name in cast(list[str], item["participants"])
        ]
        if item["beat"] is not None:
            f.beats.append(_beat_from_spec(cast(dict[str, JsonValue], item["beat"]), f))

    for item in cast(list[dict[str, JsonValue]], operations["update"]):
        f = front(cast(str, item["front"]))
        claim(f, "update")
        if item["label"] is not None:
            new_label = cast(str, item["label"])
            if new_label != f.label and new_label in reserved_labels:
                raise ValueError("Duplicate public front label")
            f.label = new_label
            reserved_labels.add(f.label)
        if item["situation"] is not None:
            f.situation = cast(str, item["situation"])
        if item["fact_refs"] is not None:
            f.fact_references = [
                _lookup(context.fact_refs, r, "fact") for r in cast(list[str], item["fact_refs"])
            ]

    for kind in ("complete", "abandon", "replace"):
        for item in cast(list[dict[str, JsonValue]], operations[kind]):
            f = front(cast(str, item["front"]), existing=kind != "replace")
            claim(f, "beat")
            if kind == "replace":
                old = _pending(f)
                successor = _beat_from_spec(cast(dict[str, JsonValue], item["beat"]), f)
                if old is not None:
                    disposition(f, "replaced", cast(str, item["reason"]), []).successor_ids = [
                        successor.beat_id
                    ]
                f.beats.append(successor)
            else:
                disposition(
                    f,
                    "completed" if kind == "complete" else "abandoned",
                    cast(str, item["reason"]),
                    cast(list[str], item.get("evidence_refs", [])),
                )

    actors_touched: set[ActorId] = set()
    for item in cast(list[dict[str, JsonValue]], operations["reassign"]):
        if item["source"] == item["destination"]:
            raise ValueError("Reassociation requires distinct source and destination")
        actor = _lookup(context.actor_refs, cast(str, item["actor"]), "actor")
        if actor in actors_touched:
            raise ValueError("Contradictory actor reassociation")
        actors_touched.add(actor)
        source = front(cast(str, item["source"])) if item["source"] is not None else None
        target = (
            front(cast(str, item["destination"]), existing=False)
            if item["destination"] is not None
            else None
        )
        _reassign_participant(
            draft,
            character_id=actor,
            source_id=source.front_id if source else None,
            destination_id=target.front_id if target else None,
        )

    for kind in ("suspend", "resume", "close"):
        for item in cast(list[dict[str, JsonValue]], operations[kind]):
            f = front(cast(str, item["front"]))
            claim(f, "status")
            if kind == "suspend":
                _suspend_front(draft, f.front_id)
            elif kind == "resume":
                _resume_front(draft, f.front_id)
            else:
                if _pending(f) is not None:
                    raise ValueError("Closure requires explicit pending beat disposition")
                f.status = "closed"
                f.participants.clear()

    for item in cast(list[dict[str, JsonValue]], operations["redistribute"]):
        sources = [front(ref) for ref in cast(list[str], item["sources"])]
        if not sources or len({f.front_id for f in sources}) != len(sources):
            raise ValueError("Redistribution requires unique sources")
        for source in sources:
            if any(fid == source.front_id for fid, _ in touched):
                raise ValueError("Contradictory redistribution")
            claim(source, "redistribute")
        targets = {
            cast(str, spec["label"]): new_front(spec)
            for spec in cast(list[dict[str, JsonValue]], item["destinations"])
        }
        if not targets:
            raise ValueError("Redistribution requires destinations")
        expected_actors = {cid for f in sources for cid in f.participants}
        mapped: set[ActorId] = set()
        for mapping in cast(list[dict[str, JsonValue]], item["participant_destinations"]):
            actor = _lookup(context.actor_refs, cast(str, mapping["actor"]), "actor")
            if actor in mapped or actor in actors_touched or actor not in expected_actors:
                raise ValueError("Invalid redistribution participant map")
            mapped.add(actor)
            target_label = cast(str | None, mapping["destination"])
            if target_label is not None:
                if target_label not in targets:
                    raise ValueError("Unknown redistribution destination")
                targets[target_label].participants.append(actor)
        if mapped != expected_actors:
            raise ValueError("Every source participant needs a destination")
        actors_touched.update(mapped)
        new_beats: dict[str, FrontBeat] = {}
        for entry in cast(list[dict[str, JsonValue]], item["new_beats"]):
            ref = cast(str, entry["front"])
            if ref not in targets or ref in new_beats:
                raise ValueError("Invalid redistribution new beat")
            new_beats[ref] = _beat_from_spec(
                cast(dict[str, JsonValue], entry["beat"]), targets[ref]
            )
            targets[ref].beats.append(new_beats[ref])
        expected = {f.front_id for f in sources if _pending(f) is not None}
        disposed: set[str] = set()
        for entry in cast(list[dict[str, JsonValue]], item["beat_dispositions"]):
            source = front(cast(str, entry["front"]))
            if source.front_id not in expected or source.front_id in disposed:
                raise ValueError("Every pending beat requires one disposition")
            disposed.add(source.front_id)
            pending = _pending(source)
            assert pending is not None
            if entry["kind"] == "move":
                target_label = cast(str | None, entry["destination"])
                if (
                    target_label is None
                    or target_label not in targets
                    or targets[target_label].beats
                ):
                    raise ValueError("Moved beat requires an unoccupied destination")
                if entry["evidence_refs"] or entry["successor_fronts"]:
                    raise ValueError("Moving cannot fabricate evidence or successors")
                source.beats.remove(pending)
                pending.status = (
                    "active" if targets[target_label].status == "active" else "suspended"
                )
                targets[target_label].beats.append(pending)
                for accepted in draft.events:
                    if (
                        accepted.event_id in pending.evidence_event_ids
                        and targets[target_label].front_id not in accepted.affected_front_ids
                    ):
                        accepted.affected_front_ids.append(targets[target_label].front_id)
            else:
                if entry["destination"] is not None:
                    raise ValueError("Terminal disposition cannot move a beat")
                disposed_beat = disposition(
                    source,
                    cast(str, entry["kind"]),
                    cast(str, entry["reason"]),
                    cast(list[str], entry["evidence_refs"]),
                )
                successors = cast(list[str], entry["successor_fronts"])
                if len(successors) != len(set(successors)) or any(
                    r not in new_beats for r in successors
                ):
                    raise ValueError("Successor must reference a new redistribution beat")
                if entry["kind"] != "replaced" and successors:
                    raise ValueError("Only replacement declares successors")
                disposed_beat.successor_ids = [new_beats[r].beat_id for r in successors]
        if disposed != expected:
            raise ValueError("Every pending beat requires one disposition")
        for source in sources:
            source.status = "closed"
            source.participants.clear()
        for target in targets.values():
            if not target.participants:
                target.status = "suspended"
                if _pending(target) is not None:
                    target.beats[-1].status = "suspended"

    decision_ids: set[str] = set()
    for item in cast(list[dict[str, JsonValue]], operations["decision_dispositions"]):
        source = front(cast(str, item["front"]))
        actor = _lookup(context.actor_refs, cast(str, item["actor"]), "actor")
        matches = [
            d
            for d in draft.decisions
            if d.front_id == source.front_id
            and d.actor_id == actor
            and d.question == item["question"]
            and d.status == "pending"
        ]
        if len(matches) != 1 or matches[0].decision_id in decision_ids:
            raise ValueError("Unknown or ambiguous pending decision")
        decision = matches[0]
        decision_ids.add(decision.decision_id)
        if item["kind"] == "invalidate":
            if item["destination"] is not None:
                raise ValueError("Invalidation cannot move a decision")
            decision.status = "invalidated"
            decision.reason = cast(str, item["reason"])
        else:
            if item["destination"] is None:
                raise ValueError("Decision move requires destination")
            target = front(cast(str, item["destination"]), existing=False)
            if actor not in target.participants or target.status == "closed":
                raise ValueError("Decision destination must own its actor")
            decision.front_id = target.front_id

    validate_front_state(
        FrontValidateInput(
            draft,
            frozenset(state.characters),
            _canonical_fact_references(state.durable_state),
        )
    )
    validate_front_physical(PhysicalValidateInput(draft, state.durable_state))
    _validate_front_presence(draft, {str(cid) for cid in state.scene.present_characters})

    if draft == context.snapshot:
        return draft
    draft.revision = state.front_state.revision + 1
    return draft


def _admit_plan(
    state: SessionState,
    raw: dict[str, JsonValue],
    context: _FrontPlannerContext,
    *,
    mode: PlannerMode,
    advance_act: bool,
    current_tick: int,
    deadline_event_ref: str | None,
) -> tuple[Direction, FrontState]:
    old = state.direction
    act_completed = bool(raw["act_completed"])
    evidence = cast(list[str], raw["act_evidence_refs"])
    if mode in {"compile", "event"} and (act_completed or evidence):
        raise ValueError("A new future plan cannot claim an already completed act")
    if mode in {"maintain", "deadline"} and old is None:
        raise ValueError("Maintenance requires an existing global roteiro")
    transition = bool(act_completed or advance_act)
    if transition and (old is None or not 0 <= old.act_index < len(old.acts)):
        raise ValueError("No current act can be advanced")
    if advance_act and deadline_event_ref not in context.event_refs:
        raise ValueError("Deadline advance requires caller-proven accepted evidence")
    if act_completed:
        if not evidence or len(evidence) != len(set(evidence)):
            raise ValueError("Act advance requires unique accepted evidence")
        if any(ref not in context.event_refs for ref in evidence):
            raise ValueError("Unknown accepted act evidence reference")
    elif evidence:
        raise ValueError("Act evidence requires an explicit transition")

    plan = raw["global_plan"]
    if mode in {"compile", "event"}:
        if not isinstance(plan, dict):
            raise ValueError("Global plan is required")
        new_acts = _validate_acts(plan["acts"])
        if not new_acts:
            raise ValueError("Initial or event global plan requires at least one act")
        kept = copy.deepcopy(old.acts[: old.act_index]) if old is not None else []
        if any(act.summary in {past.summary for past in kept} for act in new_acts):
            raise ValueError("Future rewrite repeats a retained act")
        premise = cast(str, plan["premise"]).strip()
        direction = Direction(
            premise=premise,
            acts=kept + new_acts,
            act_index=len(kept),
            act_started_tick=current_tick,
        )
    else:
        assert old is not None
        direction = copy.deepcopy(old)
        if plan is not None:
            if not isinstance(plan, dict):
                raise ValueError("Invalid global_plan")
            if cast(str, plan["premise"]).strip() != old.premise:
                raise ValueError("Ordinary maintenance cannot replace the premise")
            kept = copy.deepcopy(old.acts[: old.act_index + 1])
            new_acts = _validate_acts(plan["acts"])
            if any(act.summary in {past.summary for past in kept} for act in new_acts):
                raise ValueError("Future rewrite repeats a retained act")
            direction.acts = kept + new_acts
        if transition:
            direction.act_index += 1
            direction.act_started_tick = current_tick
        elif old.act_index >= len(old.acts) and old.act_index < len(direction.acts):
            direction.act_started_tick = current_tick

    fronts = _apply_front_operations(
        state,
        cast(int, raw["expected_front_revision"]),
        cast(dict[str, JsonValue], raw["operations"]),
        context,
    )
    return direction, fronts


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Roteiro step requires stage {stage}")

    async def _invoke_planner(
        self,
        *,
        call: ModelCall,
        state: SessionState,
        turn_number: int,
        agent_name: str,
        mode: PlannerMode,
        reason: str,
        advance_act: bool = False,
        deadline_event_ref: str | None = None,
        event: str = "",
    ) -> tuple[Direction, FrontState]:
        if mode in {"maintain", "deadline"} and state.direction is None:
            raise ValueError("Maintenance requires an existing global roteiro")
        if mode == "compile" and state.direction is not None:
            raise ValueError("Initial compilation cannot replace an existing roteiro")
        if type(state.narrative_tick) is not int or state.narrative_tick < 0:
            raise ValueError("Current world tick must be a nonnegative integer")
        if deadline_event_ref is not None and not advance_act:
            raise ValueError("Deadline evidence requires an explicit code-owned advance")
        context = _capture_context(state)
        if advance_act and deadline_event_ref not in context.event_refs:
            raise ValueError("Deadline advance requires caller-proven accepted evidence")
        old_direction = copy.deepcopy(state.direction)

        raw_schema = _build_roteiro_schema(context, mode=mode)
        admitted_schema = decode_schema(raw_schema)
        schema = JsonSchema(SchemaName(SCHEMA_NAME), admitted_schema)
        messages = _build_roteiro_messages(
            state,
            mode=mode,
            context=context,
            reason=reason,
            event=event,
            deadline_event_ref=deadline_event_ref,
        )

        call_output = await call(
            ModelInput(
                Fresh(messages, schema, _ROTEIRO_OUTPUT_TOKENS),
                Observation(
                    state.session_id,
                    turn_number,
                    agent_name,
                    "",
                    None,
                ),
                2,
            )
        )
        admitted = call_output.exchange.admitted
        if not (
            isinstance(admitted, (ObjectOutput, ValueOutput)) and isinstance(admitted.value, dict)
        ):
            raise ValueError("Roteiro planner requires a JSON object response")
        validate_value(ValueInput(admitted.value, admitted_schema))

        if state.direction != old_direction:
            raise ValueError("Stale global roteiro planner context")

        return _admit_plan(
            state,
            admitted.value,
            context,
            mode=mode,
            advance_act=advance_act,
            current_tick=state.narrative_tick,
            deadline_event_ref=deadline_event_ref,
        )

    async def plan(
        self,
        *,
        call: ModelCall,
        on_decision: RoteiroDecisionSink | None = None,
    ) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Roteiro planning requires input")

        state = initial.state
        if initial.mode == "event":
            # Ref runner._resolve_beat_hint 1759-1774: a manual event rewrites only the
            # unplayed future; the Director never receives the request text itself.
            if not initial.event.strip():
                raise ValueError("A story event must not be empty")
            direction, fronts = await self._invoke_planner(
                call=call,
                state=state,
                turn_number=initial.turn_number,
                agent_name=AGENT_EVENT,
                mode="event",
                reason="event",
                event=initial.event.strip(),
            )
            state.direction, state.front_state = direction, fronts
            if on_decision is not None:
                on_decision(
                    state.session_id,
                    initial.turn_number,
                    "event_rewrite",
                    "event",
                    tuple(f.front_id for f in state.front_state.fronts),
                    state.front_state.revision,
                    (),
                )
            self.container.ran = True
            self.container.due_event = None
            self.container.stage = "planned"
            return self

        if initial.mode == "maintain":
            if state.direction is None and not initial.roteiro_enabled:
                self.container.ran = False
                self.container.due_event = None
                self.container.stage = "planned"
                return self

            if state.direction is None:
                agent_name = AGENT_COMPILE
                planner_mode: PlannerMode = "compile"
                action: DecisionAction = "compile"
                reason = ""  # ref generate_roteiro sends no reason (roteiro.py:325)
            else:
                agent_name = AGENT_REPLAN
                planner_mode = "maintain"
                action = "maintain"
                reason = "input" if initial.first_beat else "accepted_resolution"

            direction, fronts = await self._invoke_planner(
                call=call,
                state=state,
                turn_number=initial.turn_number,
                agent_name=agent_name,
                mode=planner_mode,
                reason=reason,
            )
            state.direction, state.front_state = direction, fronts
            if on_decision is not None:
                on_decision(
                    state.session_id,
                    initial.turn_number,
                    action,
                    "local_lifecycle",
                    tuple(f.front_id for f in state.front_state.fronts),
                    state.front_state.revision,
                    (),
                )
            self.container.due_event = due_act_event(state)
            self.container.ran = True
            self.container.stage = "planned"
            return self

        # mode == "finalize"
        if state.direction is None:
            self.container.ran = False
            self.container.due_event = None
            self.container.stage = "planned"
            return self

        advance_act = initial.deadline_ref is not None
        planner_mode = "deadline" if advance_act else "maintain"
        reason = "act_deadline" if initial.deadline_ref else "accepted_resolution"
        direction, fronts = await self._invoke_planner(
            call=call,
            state=state,
            turn_number=initial.turn_number,
            agent_name=AGENT_REPLAN,
            mode=planner_mode,
            reason=reason,
            advance_act=advance_act,
            deadline_event_ref=initial.deadline_ref,
        )
        state.direction, state.front_state = direction, fronts
        if on_decision is not None:
            on_decision(
                state.session_id,
                initial.turn_number,
                "act_deadline" if initial.deadline_ref else "resolve_front",
                "accepted_events",
                initial.resolved_front_ids,
                state.front_state.revision,
                tuple(e.event_id for e in initial.accepted_events),
            )
        self.container.ran = True
        self.container.due_event = None
        self.container.stage = "planned"
        return self

    def materialize(self) -> Output:
        self._require("planned")
        return Output(due_event=self.container.due_event, ran=self.container.ran)
