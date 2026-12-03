from dataclasses import replace
from typing import Literal, Self

from backend_logic.conversation.confidentiality import run as checking_confidentiality
from backend_logic.conversation.confidentiality.contracts import (
    Redact,
    SceneFactSecrets,
    ThoughtSecrets,
)
from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.director.planning.decisions.describe import run as describe_decisions
from backend_logic.roles.director.planning.direction.describe import run as describe_direction
from backend_logic.roles.director.planning.direction.describe.contracts import (
    Input as DirectionInput,
)
from backend_logic.roles.director.prompts.system import run as rendering_system
from backend_logic.roles.director.prompts.system.contracts import Input as SystemInput
from backend_logic.roles.director.prompts.user.history import run as rendering_history
from backend_logic.roles.director.prompts.user.history.contracts import Input as HistoryInput
from backend_logic.roles.director.prompts.user.prefix import run as rendering_prefix
from backend_logic.roles.director.prompts.user.prefix.contracts import Input as PrefixInput
from backend_logic.roles.director.prompts.user.prepare import run as preparing_user
from backend_logic.roles.director.prompts.user.prepare.contracts import Input as PrepareInput
from backend_logic.roles.director.prompts.user.scene import run as rendering_scene
from backend_logic.roles.director.prompts.user.scene.contracts import Input as SceneInput
from backend_logic.roles.director.prompts.user.tail import run as rendering_tail
from backend_logic.roles.director.prompts.user.tail.contracts import Input as TailInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.director.references.forced import run as resolving_forced
from backend_logic.roles.director.references.forced.contracts import Input as ForcedInput
from backend_logic.roles.director.response.perceptions import run as scoping_perceptions
from backend_logic.roles.director.response.perceptions.contracts import Input as PerceptionInput
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.perception.scope.contracts import ScopedEvent
from backend_logic.world.physical.contracts import (
    ApertureState,
    IntegrityState,
    PhysicalDimension,
    PhysicalKind,
    PhysicalState,
    ResourceState,
    SecurityState,
    TraversabilityState,
    VitalityState,
)
from backend_logic.world.physical.vocabulary import DIMENSIONS, STATES

from .container import Container, Stage
from .contracts import (
    AGENT,
    HINT_CORRECTION,
    MAX_SPEAKERS_PER_TURN,
    BodyUpdateProposal,
    ConsultedRef,
    DecisionRequestProposal,
    DecisionResponseProposal,
    DirectorBeatProposal,
    Input,
    ModelCall,
    PhysicalProposal,
    PhysicalRead,
    PhysicalRegistrationProposal,
    PhysicalTransitionProposal,
)
from .schema import build_narrator_schema, validate_canonical_proposal


def _normalize_dashes(text: str) -> str:
    return (
        text.replace(" \u2014 ", ", ")
        .replace("\u2014", ", ")
        .replace(" \u2013 ", "-")
        .replace("\u2013", "-")
    )


def _redact(text: str, secrets: frozenset[str]) -> str:
    if not text or not secrets:
        return text
    return checking_confidentiality.run(Redact(text, secrets)).text


def _clean_fact_value(value: JsonValue, secret: frozenset[str]) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, str):
        text = value
    elif isinstance(value, (int, float)):
        text = str(value)
    else:
        return None
    normalized = _normalize_dashes(text)
    return _redact(normalized, secret)


def _public_to_canonical_actor(references: References) -> dict[str, ActorId]:
    return {name: actor_id for actor_id, name in references.actors}


def _dimension(value: object) -> PhysicalDimension:
    match value:
        case "vitality" | "aperture" | "security" | "integrity" | "traversability" | "resource":
            return value
    raise ValueError(f"Unknown physical dimension: {value!r}")


def _kind(value: object) -> PhysicalKind:
    match value:
        case "actor" | "passage" | "container" | "object" | "structure":
            return value
    raise ValueError(f"Unknown physical kind: {value!r}")


def _physical_state(value: object) -> PhysicalState:
    if isinstance(value, str):
        for vocab in STATES.values():
            if value in vocab:
                return _narrow_state(value)
    raise ValueError(f"Unknown physical state: {value!r}")


def _narrow_state(value: str) -> PhysicalState:
    state_vitality: tuple[VitalityState, ...] = ("active", "incapacitated", "dead")
    state_aperture: tuple[ApertureState, ...] = ("closed", "ajar", "open")
    state_security: tuple[SecurityState, ...] = ("unlocked", "locked", "sealed")
    state_integrity: tuple[IntegrityState, ...] = ("intact", "damaged", "destroyed")
    state_trav: tuple[TraversabilityState, ...] = ("clear", "obstructed")
    state_res: tuple[ResourceState, ...] = ("ready", "spent")
    for v in state_vitality:
        if value == v:
            return v
    for a in state_aperture:
        if value == a:
            return a
    for s in state_security:
        if value == s:
            return s
    for i in state_integrity:
        if value == i:
            return i
    for t in state_trav:
        if value == t:
            return t
    for r in state_res:
        if value == r:
            return r
    raise ValueError(f"Unknown physical state: {value!r}")


def _admitted_dict(output_value: ObjectOutput | ValueOutput) -> dict[str, JsonValue]:
    if not isinstance(output_value.value, dict):
        raise ValueError("Director response must be a JSON object")
    return output_value.value


def _str_dict(raw: object) -> dict[str, JsonValue] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("Expected object in Director response")
    return raw


def _decode_physical_proposal(
    raw_value: JsonValue, by_public: dict[str, ActorId]
) -> PhysicalProposal:
    raw = _str_dict(raw_value)
    if raw is None:
        raise ValueError("Director requires explicit physical_proposal")
    base_rev = raw.get("base_revision")
    base_front_rev = raw.get("base_front_revision")
    owner_front = raw.get("owner_front")
    if type(base_rev) is not int or type(base_front_rev) is not int:
        raise ValueError("Physical proposal requires integer revisions")
    if owner_front is not None and not isinstance(owner_front, str):
        raise ValueError("Physical proposal owner_front must be string or null")

    consulted: list[ConsultedRef] = []
    raw_refs = raw.get("consulted_refs")
    if not isinstance(raw_refs, list):
        raise ValueError("Physical proposal requires consulted_refs list")
    for item in raw_refs:
        if not isinstance(item, dict):
            raise ValueError("Consulted ref must be object")
        key = item.get("entity_key")
        dim = _dimension(item.get("dimension"))
        if not isinstance(key, str):
            raise ValueError("Consulted entity_key must be string")
        consulted.append(ConsultedRef(key, dim))

    reads: list[PhysicalRead] = []
    raw_reads = raw.get("reads")
    if not isinstance(raw_reads, list):
        raise ValueError("Physical proposal requires reads list")
    for item in raw_reads:
        if not isinstance(item, dict):
            raise ValueError("Physical read must be object")
        key = item.get("entity_key")
        dim = _dimension(item.get("dimension"))
        state = _physical_state(item.get("state"))
        if not isinstance(key, str):
            raise ValueError("Physical read entity_key must be string")
        reads.append(PhysicalRead(key, dim, state))

    registrations: list[PhysicalRegistrationProposal] = []
    raw_regs = raw.get("registrations")
    if not isinstance(raw_regs, list):
        raise ValueError("Physical proposal requires registrations list")
    for item in raw_regs:
        if not isinstance(item, dict):
            raise ValueError("Physical registration must be object")
        key = item.get("entity_key")
        kind = _kind(item.get("kind"))
        scene_key = item.get("scene_key")
        scope = item.get("scope")
        idx = item.get("perception_event_index")
        raw_dims = item.get("dimensions")
        if (
            not isinstance(key, str)
            or (scene_key is not None and not isinstance(scene_key, str))
            or (scope is not None and not isinstance(scope, str))
            or type(idx) is not int
            or not isinstance(raw_dims, dict)
        ):
            raise ValueError("Invalid physical registration entry")
        dims_map: dict[PhysicalDimension, PhysicalState] = {}
        for d_key, d_val in raw_dims.items():
            dim = _dimension(d_key)
            st = _physical_state(d_val)
            if dim not in DIMENSIONS[kind] or st not in STATES[dim]:
                raise ValueError("Invalid physical registration dimension or state")
            dims_map[dim] = st
        registrations.append(
            PhysicalRegistrationProposal(key, kind, scene_key, scope, dims_map, idx)
        )

    transitions: list[PhysicalTransitionProposal] = []
    raw_trans = raw.get("transitions")
    if not isinstance(raw_trans, list):
        raise ValueError("Physical proposal requires transitions list")
    for item in raw_trans:
        if not isinstance(item, dict):
            raise ValueError("Physical transition must be object")
        key = item.get("entity_key")
        dim = _dimension(item.get("dimension"))
        from_s = _physical_state(item.get("from_state"))
        to_s = _physical_state(item.get("to_state"))
        idx = item.get("perception_event_index")
        if not isinstance(key, str) or type(idx) is not int:
            raise ValueError("Invalid physical transition entry")
        transitions.append(PhysicalTransitionProposal(key, dim, from_s, to_s, idx))

    body_updates: list[BodyUpdateProposal] = []
    raw_bodies = raw.get("body_updates")
    if not isinstance(raw_bodies, list):
        raise ValueError("Physical proposal requires body_updates list")
    for item in raw_bodies:
        if not isinstance(item, dict):
            raise ValueError("Body update must be object")
        actor_pub = item.get("actor_ref")
        field_name = item.get("field")
        before = item.get("before")
        after = item.get("after")
        idx = item.get("perception_event_index")
        if (
            not isinstance(actor_pub, str)
            or actor_pub not in by_public
            or field_name not in ("outfit", "physical_description")
            or not isinstance(before, str)
            or not isinstance(after, str)
            or type(idx) is not int
        ):
            raise ValueError("Invalid body update entry")
        body_field: Literal["outfit", "physical_description"] = (
            "outfit" if field_name == "outfit" else "physical_description"
        )
        body_updates.append(
            BodyUpdateProposal(by_public[actor_pub], body_field, before, after, idx)
        )

    return PhysicalProposal(
        base_revision=base_rev,
        base_front_revision=base_front_rev,
        owner_front=owner_front,
        consulted_refs=consulted,
        reads=reads,
        registrations=registrations,
        transitions=transitions,
        body_updates=body_updates,
    )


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
            raise RuntimeError(f"Director-beat step requires stage {stage}")

    def prepare_prompt(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Director beat requires input")
        direction_lines = (
            describe_direction.run(
                DirectionInput(
                    initial.direction,
                    initial.front_state,
                    initial.characters,
                    initial.front_id,
                )
            )
            if initial.direction is not None or initial.front_id is not None
            else None
        )
        decision_lines = describe_decisions.run(initial.decision_context)
        director_lines = initial.extra_context + decision_lines
        prepared = preparing_user.run(
            PrepareInput(
                initial.characters,
                initial.scene,
                initial.history,
                initial.physical_context,
                initial.local_context,
                initial.story_summary,
                direction_lines,
                director_lines,
            )
        )
        references = prepared.references
        forced = resolving_forced.run(ForcedInput(references, initial.forced_speaker))
        present_public = tuple(references.public(cid) for cid in references.present)
        system_prompt = rendering_system.run(
            SystemInput(present_public, initial.narrator_directives)
        )
        prefix_prompt = rendering_prefix.run(
            PrefixInput(
                initial.characters,
                initial.scene,
                references,
                None if initial.local_context is None else initial.local_context.actors,
                prepared.story_summary,
            )
        )
        history_prompt = rendering_history.run(
            HistoryInput(prefix_prompt, references, prepared.history, prepared.event_lines)
        )
        scene_prompt = rendering_scene.run(
            SceneInput(
                history_prompt,
                initial.characters,
                initial.scene,
                references,
                initial.physical_context,
                None if initial.local_context is None else initial.local_context.actors,
            )
        )
        user_prompt = rendering_tail.run(
            TailInput(
                scene_prompt,
                prepared.direction_lines,
                initial.narrator_hint,
                prepared.extra_context,
                forced,
            )
        )

        pressure_requested = bool(
            initial.narrator_hint.strip() and not initial.hint_is_control_signal
        )
        extra_required = list(initial.extra_schema_required)
        if pressure_requested and "manifested_event_index" not in extra_required:
            extra_required.append("manifested_event_index")
        raw_schema = build_narrator_schema(
            list(present_public),
            forced_public_speaker=forced.public_reference,
            physical_context=initial.physical_context,
            extra_properties=initial.extra_schema_properties,
            extra_required=tuple(extra_required),
        )
        self.container.references = references
        self.container.forced_public = forced.public_reference
        self.container.schema_def = raw_schema
        self.container.request = ModelInput(
            Fresh(
                (Message("system", system_prompt), Message("user", user_prompt.text)),
                JsonSchema(SchemaName("narrator_turn"), decode_schema(raw_schema)),
                initial.output_tokens,
            ),
            Observation(initial.session_id, initial.turn_number, AGENT, "", None),
            2,
        )
        self.container.stage = "prepared"
        return self

    async def call_model(self, *, call: ModelCall) -> Self:
        self._require("prepared")
        initial, request = self.container.input, self.container.request
        if initial is None or request is None:
            raise RuntimeError("Director beat call requires prepared request")
        output = await call(request)
        pressure_requested = bool(
            initial.narrator_hint.strip() and not initial.hint_is_control_signal
        )
        admitted = output.exchange.admitted
        if isinstance(admitted, (ObjectOutput, ValueOutput)) and isinstance(admitted.value, dict):
            raw_idx = admitted.value.get("manifested_event_index")
            if pressure_requested and raw_idx is None:
                retry_request = replace(
                    request,
                    request=replace(
                        request.request,
                        messages=(*request.request.messages, Message("user", HINT_CORRECTION)),
                    ),
                    observation=replace(request.observation, guard_retry="hint_omitted"),
                )
                output = await call(retry_request)
        self.container.output = output
        self.container.stage = "called"
        return self

    def decode_and_admit(self) -> Self:
        self._require("called")
        initial, references, output = (
            self.container.input,
            self.container.references,
            self.container.output,
        )
        if initial is None or references is None or output is None:
            raise RuntimeError("Director beat admission requires model output")
        admitted = output.exchange.admitted
        if not isinstance(admitted, (ObjectOutput, ValueOutput)):
            raise ValueError("Director response must be a JSON object")
        raw = _admitted_dict(admitted)
        by_public = _public_to_canonical_actor(references)
        canonical_names = dict(references.actors)
        present_ids = set(references.present)

        if "return_control" in raw:
            raise ValueError("Retired return_control field is not a decision proposal")
        if "next_speakers" not in raw or "perception_events" not in raw:
            raise ValueError("Director response is missing required fields")

        # Decode and clamp perception_events via roles/director/response/perceptions
        scoped_raw = scoping_perceptions.run(
            PerceptionInput(raw["perception_events"], canonical_names, initial.scene)
        )
        source_indices = [event.source_index for event in scoped_raw]
        kept_index_map: dict[int, int] = {int(src): dst for dst, src in enumerate(source_indices)}

        # Rebase and decode decision requests/responses against kept event indices
        raw_reqs = raw.get("decision_requests")
        raw_resps = raw.get("decision_responses")
        if not isinstance(raw_reqs, list) or not isinstance(raw_resps, list):
            raise ValueError("Director decision proposals require arrays")
        dec_reqs: list[DecisionRequestProposal] = []
        for item in raw_reqs:
            if not isinstance(item, dict):
                raise ValueError("Invalid decision_requests item shape")
            actor_pub = item.get("actor_ref")
            question = item.get("question")
            deps = item.get("depends_on_event_indices")
            if (
                not isinstance(actor_pub, str)
                or actor_pub not in by_public
                or not isinstance(question, str)
                or not isinstance(deps, list)
            ):
                raise ValueError("Invalid decision request entry")
            rebased_deps: list[int] = []
            for dep in deps:
                if type(dep) is not int or dep not in kept_index_map:
                    raise ValueError("Decision lost its linked perception event")
                rebased_deps.append(kept_index_map[dep])
            dec_reqs.append(DecisionRequestProposal(by_public[actor_pub], question, rebased_deps))

        dec_resps: list[DecisionResponseProposal] = []
        for item in raw_resps:
            if not isinstance(item, dict):
                raise ValueError("Invalid decision_responses item shape")
            actor_pub = item.get("actor_ref")
            question = item.get("question")
            idx = item.get("resolution_event_index")
            if (
                not isinstance(actor_pub, str)
                or actor_pub not in by_public
                or not isinstance(question, str)
                or type(idx) is not int
                or idx not in kept_index_map
            ):
                raise ValueError("Decision lost its linked perception event")
            dec_resps.append(
                DecisionResponseProposal(by_public[actor_pub], question, kept_index_map[idx])
            )

        # Decode and rebase physical_proposal
        physical = _decode_physical_proposal(raw.get("physical_proposal"), by_public)
        for reg in physical.registrations:
            if reg.perception_event_index not in kept_index_map:
                raise ValueError("Physical consequence lost its linked perception event")
        for trans in physical.transitions:
            if trans.perception_event_index not in kept_index_map:
                raise ValueError("Physical consequence lost its linked perception event")
        for body in physical.body_updates:
            if body.perception_event_index not in kept_index_map:
                raise ValueError("Physical consequence lost its linked perception event")
        rebased_physical = PhysicalProposal(
            base_revision=physical.base_revision,
            base_front_revision=physical.base_front_revision,
            owner_front=physical.owner_front,
            consulted_refs=physical.consulted_refs,
            reads=physical.reads,
            registrations=[
                replace(r, perception_event_index=kept_index_map[r.perception_event_index])
                for r in physical.registrations
            ],
            transitions=[
                replace(t, perception_event_index=kept_index_map[t.perception_event_index])
                for t in physical.transitions
            ],
            body_updates=[
                replace(b, perception_event_index=kept_index_map[b.perception_event_index])
                for b in physical.body_updates
            ],
        )

        # Normalize next_speakers
        valid_speakers: set[ActorId | Literal["Narrator"]] = {*present_ids, "Narrator"}
        if initial.forced_speaker in valid_speakers and initial.forced_speaker is not None:
            next_speakers: list[ActorId | Literal["Narrator"]] = [initial.forced_speaker]
        else:
            raw_queue = raw.get("next_speakers")
            queue: list[ActorId | Literal["Narrator"]] = []
            if isinstance(raw_queue, list):
                for entry in raw_queue:
                    if entry == "Narrator":
                        break
                    if isinstance(entry, str) and entry in by_public:
                        cid = by_public[entry]
                        if cid in present_ids and cid not in queue:
                            queue.append(cid)
            next_speakers = queue[:MAX_SPEAKERS_PER_TURN] or ["Narrator"]

        # Redact and normalize perception_events
        thought_secrets = checking_confidentiality.run(
            ThoughtSecrets(initial.history, initial.characters, initial.scene)
        ).tokens
        scoped_events: list[ScopedEvent] = [
            replace(event, content=_redact(_normalize_dashes(event.content), thought_secrets))
            for event in scoped_raw
        ]

        # Zone moves & zone link updates
        zone_moves: dict[ActorId, str] = {}
        raw_moves = raw.get("zone_moves")
        if isinstance(raw_moves, dict):
            for pub_name, zone in raw_moves.items():
                if (
                    pub_name in by_public
                    and isinstance(zone, str)
                    and zone.strip()
                    and len(zone.strip()) <= 60
                ):
                    cid = by_public[pub_name]
                    if cid in present_ids:
                        zone_moves[cid] = zone.strip()

        zone_links: dict[str, list[str]] = {}
        raw_links = raw.get("zone_link_updates")
        if isinstance(raw_links, dict) and initial.scene.zones:
            for zone, audible in raw_links.items():
                if zone in initial.scene.zones and isinstance(audible, list):
                    deduped: list[str] = []
                    for other in audible:
                        if (
                            isinstance(other, str)
                            and other in initial.scene.zones
                            and other != zone
                            and other not in deduped
                        ):
                            deduped.append(other)
                    zone_links[zone] = deduped

        # Extract blocking (scene_blocking.character_zones)
        blocking: dict[ActorId, str] = {}
        raw_blocking = raw.get("scene_blocking")
        if isinstance(raw_blocking, dict):
            raw_zones = raw_blocking.get("character_zones")
            if isinstance(raw_zones, dict):
                for pub_name, where in raw_zones.items():
                    if pub_name not in by_public:
                        continue
                    cid = by_public[pub_name]
                    if cid not in present_ids:
                        continue
                    text = _normalize_dashes(str(where or ""))
                    text = _redact(text, thought_secrets).strip()[:160]
                    if text:
                        blocking[cid] = text

        # Scene update & mood updates
        scene_fact_secrets = checking_confidentiality.run(
            SceneFactSecrets(initial.history, initial.characters, initial.scene)
        ).tokens
        raw_su = raw.get("scene_update")
        scene_update: dict[str, str | None] | None = (
            {k: _clean_fact_value(v, scene_fact_secrets) for k, v in raw_su.items()}
            if isinstance(raw_su, dict)
            else None
        )
        raw_mu = raw.get("mood_updates")
        mood_updates: dict[ActorId, str] | None = (
            {
                by_public[k]: _normalize_dashes(v)
                for k, v in raw_mu.items()
                if k in by_public and isinstance(v, str)
            }
            if isinstance(raw_mu, dict)
            else None
        )

        # Manifestation index rebase
        raw_manifest = raw.get("manifested_event_index")
        manifest_idx: int | None = None
        if raw_manifest is not None:
            if type(raw_manifest) is not int:
                raise ValueError("Invalid manifested event reference")
            manifest_idx = kept_index_map.get(raw_manifest)

        # Time skip & plugin extension keys
        raw_ticks = raw.get("time_skip_ticks")
        ticks = raw_ticks if type(raw_ticks) is int else 0
        raw_summary = raw.get("time_skip_summary")
        summary = raw_summary if isinstance(raw_summary, str) else ""
        extensions: dict[str, JsonValue] = {
            key: raw[key] for key in initial.extra_schema_properties if key in raw
        }

        proposal = DirectorBeatProposal(
            next_speakers=next_speakers,
            perception_events=scoped_events,
            scene_update=scene_update,
            mood_updates=mood_updates,
            physical_proposal=rebased_physical,
            zone_moves=zone_moves,
            zone_link_updates=zone_links,
            decision_requests=dec_reqs,
            decision_responses=dec_resps,
            time_skip_ticks=ticks,
            time_skip_summary=summary,
            manifested_event_index=manifest_idx,
            blocking=blocking,
            extensions=extensions,
        )
        pressure_requested = bool(
            initial.narrator_hint.strip() and not initial.hint_is_control_signal
        )
        validate_canonical_proposal(
            proposal,
            initial.characters,
            initial.scene,
            initial.physical_context,
            pressure_requested=pressure_requested,
        )
        self.container.proposal = proposal
        self.container.stage = "admitted"
        return self

    def materialize(self) -> DirectorBeatProposal:
        self._require("admitted")
        if self.container.proposal is None:
            raise RuntimeError("Director beat has not completed admission")
        return self.container.proposal
