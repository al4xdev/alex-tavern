"""Canonical checks of a decoded Director proposal against the world it was asked about.

Shared by the beat (whole proposal) and physical admission (physical shape); independent
of the JSON schema builder in `schema/`, so a schema wrapper cannot weaken them.
"""

from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalKind
from backend_logic.world.physical.vocabulary import DIMENSIONS
from backend_logic.world.scene.contracts import Scene

from .contracts import DirectorBeatProposal, PhysicalProposal

REQUIRED_DIMENSIONS_BY_KIND: dict[PhysicalKind, frozenset[PhysicalDimension]] = {
    "actor": frozenset({"vitality"}),
    "passage": frozenset(),
    "container": frozenset({"aperture"}),
    "object": frozenset({"integrity"}),
    "structure": frozenset({"integrity"}),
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
