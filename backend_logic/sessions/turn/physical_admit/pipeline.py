from collections.abc import Callable
from copy import deepcopy
from typing import Self

from backend_logic.roles.director.beat.validation import validate_physical_proposal_shape
from backend_logic.roles.director.physical.capture.contracts import CapturedEntity
from backend_logic.world.characters.contracts import ActorId, Body
from backend_logic.world.physical.contracts import (
    ActorDimensions,
    ActorEntity,
    ApertureState,
    ContainerDimensions,
    ContainerEntity,
    IntegrityState,
    ObjectDimensions,
    ObjectEntity,
    PassageDimensions,
    PassageEntity,
    PhysicalDimension,
    PhysicalEntity,
    PhysicalState,
    PhysicalTransition,
    PhysicalValue,
    ResourceState,
    SecurityState,
    StructureDimensions,
    StructureEntity,
    TraversabilityState,
    VitalityState,
)
from backend_logic.world.physical.receipts import PhysicalReceipt
from backend_logic.world.physical.transition.contracts import Input as BatchInput
from backend_logic.world.physical.transition.run import run as applying_physical_batch

from .container import Container, Stage
from .contracts import Input, PhysicalAdmission, StalePhysicalSnapshotError


def _captured_map(
    entities: tuple[CapturedEntity, ...],
) -> dict[str, CapturedEntity]:
    return {entity.key: entity for entity in entities}


def _captured_dims(
    entity: CapturedEntity,
) -> dict[PhysicalDimension, tuple[str, int, str, str | None]]:
    out: dict[PhysicalDimension, tuple[str, int, str, str | None]] = {}
    for dim, pv in entity.dimensions:
        out[dim] = (
            pv.state,
            pv.updated_turn_number,
            pv.updated_update_id,
            pv.updated_transition_id,
        )
    return out


def _live_dims(entity: PhysicalEntity) -> dict[PhysicalDimension, tuple[str, int, str, str | None]]:
    out: dict[PhysicalDimension, tuple[str, int, str, str | None]] = {}
    match entity:
        case ActorEntity():
            pv_v = entity.dimensions["vitality"]
            out["vitality"] = (
                pv_v.state,
                pv_v.updated_turn_number,
                pv_v.updated_update_id,
                pv_v.updated_transition_id,
            )
        case PassageEntity():
            if "aperture" in entity.dimensions:
                pv = entity.dimensions["aperture"]
                out["aperture"] = (
                    pv.state,
                    pv.updated_turn_number,
                    pv.updated_update_id,
                    pv.updated_transition_id,
                )
            if "security" in entity.dimensions:
                pv_s = entity.dimensions["security"]
                out["security"] = (
                    pv_s.state,
                    pv_s.updated_turn_number,
                    pv_s.updated_update_id,
                    pv_s.updated_transition_id,
                )
            if "integrity" in entity.dimensions:
                pv_i = entity.dimensions["integrity"]
                out["integrity"] = (
                    pv_i.state,
                    pv_i.updated_turn_number,
                    pv_i.updated_update_id,
                    pv_i.updated_transition_id,
                )
            if "traversability" in entity.dimensions:
                pv_t = entity.dimensions["traversability"]
                out["traversability"] = (
                    pv_t.state,
                    pv_t.updated_turn_number,
                    pv_t.updated_update_id,
                    pv_t.updated_transition_id,
                )
        case ContainerEntity():
            pv_a = entity.dimensions["aperture"]
            out["aperture"] = (
                pv_a.state,
                pv_a.updated_turn_number,
                pv_a.updated_update_id,
                pv_a.updated_transition_id,
            )
            if "security" in entity.dimensions:
                pv_cs = entity.dimensions["security"]
                out["security"] = (
                    pv_cs.state,
                    pv_cs.updated_turn_number,
                    pv_cs.updated_update_id,
                    pv_cs.updated_transition_id,
                )
            if "integrity" in entity.dimensions:
                pv_ci = entity.dimensions["integrity"]
                out["integrity"] = (
                    pv_ci.state,
                    pv_ci.updated_turn_number,
                    pv_ci.updated_update_id,
                    pv_ci.updated_transition_id,
                )
        case ObjectEntity():
            pv_oi = entity.dimensions["integrity"]
            out["integrity"] = (
                pv_oi.state,
                pv_oi.updated_turn_number,
                pv_oi.updated_update_id,
                pv_oi.updated_transition_id,
            )
            if "resource" in entity.dimensions:
                pv_or = entity.dimensions["resource"]
                out["resource"] = (
                    pv_or.state,
                    pv_or.updated_turn_number,
                    pv_or.updated_update_id,
                    pv_or.updated_transition_id,
                )
        case StructureEntity():
            pv_si = entity.dimensions["integrity"]
            out["integrity"] = (
                pv_si.state,
                pv_si.updated_turn_number,
                pv_si.updated_update_id,
                pv_si.updated_transition_id,
            )
    return out


def _as_vitality(s: PhysicalState) -> VitalityState:
    if s in ("active", "incapacitated", "dead"):
        return s
    raise ValueError(f"Invalid vitality state: {s!r}")


def _as_aperture(s: PhysicalState) -> ApertureState:
    if s in ("closed", "ajar", "open"):
        return s
    raise ValueError(f"Invalid aperture state: {s!r}")


def _as_security(s: PhysicalState) -> SecurityState:
    if s in ("unlocked", "locked", "sealed"):
        return s
    raise ValueError(f"Invalid security state: {s!r}")


def _as_integrity(s: PhysicalState) -> IntegrityState:
    if s in ("intact", "damaged", "destroyed"):
        return s
    raise ValueError(f"Invalid integrity state: {s!r}")


def _as_traversability(s: PhysicalState) -> TraversabilityState:
    if s in ("clear", "obstructed"):
        return s
    raise ValueError(f"Invalid traversability state: {s!r}")


def _as_resource(s: PhysicalState) -> ResourceState:
    if s in ("ready", "spent"):
        return s
    raise ValueError(f"Invalid resource state: {s!r}")


def _build_registered_entity(
    entity_id: str,
    key: str,
    kind: str,
    scene_key: str | None,
    step: int,
    update_id: str,
    raw_dims: dict[PhysicalDimension, PhysicalState],
) -> PhysicalEntity:
    identity = (entity_id, key, scene_key, step, update_id)
    match kind:
        case "actor":
            return ActorEntity(
                *identity,
                ActorDimensions(
                    vitality=PhysicalValue(
                        _as_vitality(raw_dims["vitality"]), step, update_id, None
                    )
                ),
            )
        case "passage":
            passage: PassageDimensions = {}
            if "aperture" in raw_dims:
                passage["aperture"] = PhysicalValue(
                    _as_aperture(raw_dims["aperture"]), step, update_id, None
                )
            if "security" in raw_dims:
                passage["security"] = PhysicalValue(
                    _as_security(raw_dims["security"]), step, update_id, None
                )
            if "integrity" in raw_dims:
                passage["integrity"] = PhysicalValue(
                    _as_integrity(raw_dims["integrity"]), step, update_id, None
                )
            if "traversability" in raw_dims:
                passage["traversability"] = PhysicalValue(
                    _as_traversability(raw_dims["traversability"]), step, update_id, None
                )
            return PassageEntity(*identity, passage)
        case "container":
            container = ContainerDimensions(
                aperture=PhysicalValue(_as_aperture(raw_dims["aperture"]), step, update_id, None)
            )
            if "security" in raw_dims:
                container["security"] = PhysicalValue(
                    _as_security(raw_dims["security"]), step, update_id, None
                )
            if "integrity" in raw_dims:
                container["integrity"] = PhysicalValue(
                    _as_integrity(raw_dims["integrity"]), step, update_id, None
                )
            return ContainerEntity(*identity, container)
        case "object":
            obj = ObjectDimensions(
                integrity=PhysicalValue(_as_integrity(raw_dims["integrity"]), step, update_id, None)
            )
            if "resource" in raw_dims:
                obj["resource"] = PhysicalValue(
                    _as_resource(raw_dims["resource"]), step, update_id, None
                )
            return ObjectEntity(*identity, obj)
        case "structure":
            return StructureEntity(
                *identity,
                StructureDimensions(
                    integrity=PhysicalValue(
                        _as_integrity(raw_dims["integrity"]), step, update_id, None
                    )
                ),
            )
    raise ValueError(f"Unknown physical entity kind: {kind!r}")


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
            raise RuntimeError(f"Physical-admit step requires stage {stage}")

    def verify_reads_and_snapshot(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Physical admission requires input")
        state, proposal, context, step = (
            initial.state,
            initial.proposal,
            initial.context,
            initial.step,
        )
        validate_physical_proposal_shape(proposal, context)
        if type(step) is not int or step < 1:
            raise ValueError("Invalid physical resolution turn")

        captured = _captured_map(context.entities)
        physical = proposal.physical_proposal
        refs: set[tuple[str, PhysicalDimension]] = set()
        for item in physical.consulted_refs:
            ref = (item.entity_key, item.dimension)
            if ref in refs:
                raise ValueError("Duplicate consulted physical reference")
            cap = captured.get(ref[0])
            if cap is None or ref[1] not in _captured_dims(cap):
                raise ValueError("Unknown consulted physical reference")
            refs.add(ref)

        reads: dict[tuple[str, PhysicalDimension], str] = {}
        for read_item in physical.reads:
            ref = (read_item.entity_key, read_item.dimension)
            if ref in reads or ref not in refs:
                raise ValueError("Duplicate or unconsulted physical read")
            cap = captured[ref[0]]
            cap_dims = _captured_dims(cap)
            if read_item.state != cap_dims[ref[1]][0]:
                raise ValueError("Physical read disagrees with captured state")
            reads[ref] = read_item.state

        required: dict[tuple[str, PhysicalDimension], str] = {
            (key, dim): val for key, dim, val in context.required_reads
        }
        for trans in physical.transitions:
            required[(trans.entity_key, trans.dimension)] = trans.from_state
        if any(reads.get(ref) != req_state for ref, req_state in required.items()):
            raise ValueError("Missing or conflicting required physical read")

        if (state.revision, state.front_state.revision) != (
            context.game_revision,
            context.front_revision,
        ):
            raise StalePhysicalSnapshotError("Stale physical proposal revision")

        live_by_key = {
            entity.key: entity for entity in state.durable_state.physical_entities.values()
        }
        for key, dim in refs:
            cap = captured[key]
            live = live_by_key.get(key)
            if live is None:
                raise StalePhysicalSnapshotError("Stale consulted physical reference")
            cap_dim_map = _captured_dims(cap)
            live_dim_map = _live_dims(live)
            if dim not in live_dim_map or (
                cap.entity_id,
                cap.key,
                cap.kind,
                cap.scene_key,
                cap.registered_turn_number,
                cap.registered_update_id,
                cap_dim_map[dim],
            ) != (
                live.entity_id,
                live.key,
                live.kind,
                live.scene_key,
                live.registered_turn_number,
                live.registered_update_id,
                live_dim_map[dim],
            ):
                raise StalePhysicalSnapshotError("Stale consulted physical reference")

        self.container.stage = "reads_checked"
        return self

    def admit_bodies(self) -> Self:
        self._require("reads_checked")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Physical body admission requires input")
        state, proposal, context = initial.state, initial.proposal, initial.context
        by_actor_id = {body.actor_id: body for body in context.bodies}
        if len(by_actor_id) != len(context.bodies):
            raise ValueError("Ambiguous captured body reference")
        staged: dict[ActorId, Body] = {}
        writes: set[tuple[ActorId, str]] = set()
        events = proposal.perception_events
        for update in proposal.physical_proposal.body_updates:
            snap = by_actor_id.get(update.actor_ref)
            if snap is None:
                raise ValueError("Unknown captured body actor reference")
            target = (snap.actor_id, update.field)
            if target in writes:
                raise ValueError("Duplicate body field update")
            writes.add(target)
            snap_val = snap.outfit if update.field == "outfit" else snap.physical_description
            if update.before != snap_val:
                raise ValueError("Body update disagrees with captured value")
            if update.before == update.after:
                raise ValueError("Body update must not be a no-op")
            actor = state.characters.get(snap.actor_id)
            if actor is None or snap.actor_id not in state.scene.present_characters:
                raise StalePhysicalSnapshotError("Stale captured body reference")
            live_val = (
                actor.body.outfit if update.field == "outfit" else actor.body.physical_description
            )
            if actor.mind.name != snap.actor_name or live_val != update.before:
                raise StalePhysicalSnapshotError("Stale captured body reference")
            ev = events[update.perception_event_index]
            if ev.kind != "physical_outcome" or ev.subject != snap.actor_id:
                raise ValueError("Body update requires its target's canonical physical outcome")
            if snap.actor_id not in staged:
                staged[snap.actor_id] = deepcopy(actor.body)
            if update.field == "outfit":
                staged[snap.actor_id].outfit = update.after
            else:
                staged[snap.actor_id].physical_description = update.after
        self.container.bodies = staged
        self.container.stage = "bodies_checked"
        return self

    def apply_batch(self, *, new_id: Callable[[], str]) -> Self:
        self._require("bodies_checked")
        initial, bodies = self.container.input, self.container.bodies
        if initial is None or bodies is None:
            raise RuntimeError("Physical batch application requires checked reads and bodies")
        state, proposal, context, step = (
            initial.state,
            initial.proposal,
            initial.context,
            initial.step,
        )
        physical = proposal.physical_proposal
        actor_ids_by_name = dict(context.actor_ids_by_name)
        captured = _captured_map(context.entities)
        live_by_key = {
            entity.key: entity for entity in state.durable_state.physical_entities.values()
        }

        registrations: list[PhysicalEntity] = []
        transitions: list[PhysicalTransition] = []
        receipts: dict[int, list[PhysicalReceipt]] = {}
        reg_keys: set[str] = set()
        writes: set[tuple[str, PhysicalDimension]] = set()

        for reg in physical.registrations:
            key = reg.entity_key
            if key in live_by_key or key in reg_keys or key in state.scene.physical_facts:
                raise ValueError("Physical registration key has another authority")
            if reg.kind != "actor" and key in actor_ids_by_name:
                raise ValueError("Actor public key cannot register another physical kind")
            if reg.kind == "actor" and key not in actor_ids_by_name:
                raise ValueError("Physical actor requires a canonical public actor reference")
            reg_keys.add(key)
            identity = actor_ids_by_name[key] if reg.kind == "actor" else new_id()
            update_id = new_id()
            entity = _build_registered_entity(
                identity, key, reg.kind, reg.scene_key, step, update_id, reg.dimensions
            )
            registrations.append(entity)
            for dim, st in reg.dimensions.items():
                receipts.setdefault(reg.perception_event_index, []).append(
                    PhysicalReceipt(
                        "registration",
                        identity,
                        key,
                        reg.kind,
                        dim,
                        None,
                        st,
                        update_id,
                        None,
                        step,
                    )
                )

        for tr in physical.transitions:
            ref = (tr.entity_key, tr.dimension)
            if tr.entity_key in reg_keys or ref in writes:
                raise ValueError("Duplicate physical write or same-turn registration/transition")
            writes.add(ref)
            cap = captured.get(tr.entity_key)
            live = live_by_key.get(tr.entity_key)
            if cap is None or live is None or cap.entity_id != live.entity_id:
                raise ValueError("Out-of-scope physical transition")
            transition_id = new_id()
            update_id = new_id()
            transitions.append(
                PhysicalTransition(
                    transition_id,
                    cap.entity_id,
                    tr.entity_key,
                    tr.dimension,
                    tr.from_state,
                    tr.to_state,
                    step,
                    update_id,
                )
            )
            receipts.setdefault(tr.perception_event_index, []).append(
                PhysicalReceipt(
                    "transition",
                    cap.entity_id,
                    tr.entity_key,
                    cap.kind,
                    tr.dimension,
                    tr.from_state,
                    tr.to_state,
                    update_id,
                    transition_id,
                    step,
                )
            )

        cast = frozenset(state.characters)
        next_world = applying_physical_batch(
            BatchInput(state.durable_state, registrations, transitions, step, cast)
        )
        if any(
            entity.key in state.scene.physical_facts
            for entity in next_world.physical_entities.values()
        ):
            raise ValueError("Typed physical entity cannot have an editable fact-tag authority")
        self.container.output = PhysicalAdmission(next_world, receipts, bodies)
        self.container.stage = "applied"
        return self

    def materialize(self) -> PhysicalAdmission:
        self._require("applied")
        if self.container.output is None:
            raise RuntimeError("Physical admission has not completed")
        return self.container.output
