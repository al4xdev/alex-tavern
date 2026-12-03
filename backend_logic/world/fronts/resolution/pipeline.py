from collections.abc import Callable
from copy import deepcopy
from typing import Self

from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.roles.director.planning.decisions.capture.contracts import DecisionContext
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.physical.contracts import DurableState

from ..contracts import FrontEvent, FrontState, PendingDecision
from ..physical.validate import run as validate_front_physical
from ..physical.validate.contracts import Input as FrontPhysicalInput
from ..validate import run as validate_front_graph
from ..validate.contracts import Input as FrontGraphInput
from .container import Container, Stage
from .contracts import (
    AcknowledgeDraft,
    AdmitFrontEvents,
    AttestDecisionResponses,
    Input,
    Output,
    PreparedDecisionResponses,
    PrepareDecisionResponses,
    RoundCandidate,
    RoundSelection,
    SelectRound,
    StageDecisionRequests,
    StageFrontResolution,
    StopReason,
)


def _fact_references(world: DurableState) -> frozenset[str]:
    return frozenset(
        f"{entity.entity_id}.{dim}"
        for entity in world.physical_entities.values()
        for dim in (("vitality",) if entity.kind == "actor" else tuple(entity.dimensions.keys()))
    )


def _validate_front_full(
    front_state: FrontState, world: DurableState, character_ids: frozenset[ActorId]
) -> None:
    validate_front_physical.run(FrontPhysicalInput(front_state, world))
    validate_front_graph.run(FrontGraphInput(front_state, character_ids, _fact_references(world)))


def _dependencies_ready(state: FrontState, refs: tuple[str, ...]) -> bool:
    events = {event.event_id for event in state.events}
    decisions = {decision.decision_id: decision for decision in state.decisions}
    if len(refs) != len(set(refs)):
        raise ValueError("Duplicate dependency reference")
    if any(ref not in events and ref not in decisions for ref in refs):
        raise ValueError("Unknown dependency reference")
    return all(ref in events or decisions[ref].status == "answered" for ref in refs)


def _validate_scheduler_state(
    state: FrontState, character_ids: frozenset[ActorId], fact_references: frozenset[str]
) -> None:
    validate_front_graph.run(FrontGraphInput(state, character_ids, fact_references))
    decisions = {item.decision_id: item for item in state.decisions}
    event_ids = {item.event_id for item in state.events}
    if event_ids & decisions.keys():
        raise ValueError("Ambiguous event/decision dependency identity")
    for decision in state.decisions:
        if len(set(decision.depends_on)) != len(decision.depends_on):
            raise ValueError("Duplicate decision dependency")
        _dependencies_ready(state, tuple(decision.depends_on))
        owner = next((f for f in state.fronts if f.front_id == decision.front_id), None)
        if (
            decision.status == "pending"
            and decision.front_id is not None
            and (owner is None or owner.status != "active")
        ):
            raise ValueError("Pending decision requires an active front; invalidate explicitly")
    remaining = set(decisions)
    while remaining:
        ready = {key for key in remaining if not (set(decisions[key].depends_on) & remaining)}
        if not ready:
            raise ValueError("Cyclic decision dependencies")
        remaining -= ready


def _admit_front_events(
    initial: AdmitFrontEvents, *, new_id: Callable[[], str]
) -> list[FrontEvent]:
    accepted: list[FrontEvent] = []
    used_refs = {event.public_reference for event in initial.front_state.events}
    ordinal = 1
    for index, event in enumerate(initial.proposal.perception_events):
        while f"Acontecimento {ordinal} do turno {initial.step}" in used_refs:
            ordinal += 1
        public_ref = f"Acontecimento {ordinal} do turno {initial.step}"
        used_refs.add(public_ref)
        ordinal += 1
        witnesses = sorted(set(event.witnesses))
        witness_set = set(witnesses)
        affected: set[str] = {initial.front_id} if initial.front_id is not None else set()
        affected.update(
            front.front_id
            for front in initial.front_state.fronts
            if front.status != "closed" and (set(front.participants) & witness_set)
        )
        accepted.append(
            FrontEvent(
                event_id=new_id(),
                origin_front_id=initial.front_id,
                affected_front_ids=sorted(affected),
                event_kind=event.kind,
                physical_changes=deepcopy(initial.receipts_by_event.get(index, [])),
                content=event.content,
                public_reference=public_ref,
                witness_ids=witnesses,
                delivered_front_ids=[initial.front_id] if initial.front_id is not None else [],
                turn_number=initial.step,
            )
        )
    return accepted


def _stage_front_resolution(initial: StageFrontResolution) -> FrontState:
    draft = deepcopy(initial.front_state)
    front = next((f for f in draft.fronts if f.front_id == initial.front_id), None)
    if initial.front_id is not None and (front is None or front.status != "active"):
        raise ValueError("Resolution requires an active front")
    if type(initial.step) is not int or initial.step < 1:
        raise ValueError("Invalid resolution turn")
    if any(event.turn_number != initial.step for event in initial.events):
        raise ValueError("Resolution events must belong to the accepted turn")
    draft.events.extend(deepcopy(initial.events))
    pending = tuple(att for att in initial.attainments)
    if initial.front_id is None and pending:
        raise ValueError("Global resolution cannot declare beat physical attainment")
    if front is not None:
        beat = next((b for b in front.beats if b.status == "active"), None)
        if beat is None:
            if pending:
                raise ValueError("Physical attainment requires an active beat")
        else:
            # Ref front_resolution.stage_front_resolution: a resolution spends budget;
            # only a proven physical attainment records evidence, never mere receipt.
            beat.resolutions_elapsed += 1
            if pending:
                events_by_id = {event.event_id: event for event in initial.events}
                entities_by_key = {
                    entity.key: entity
                    for entity in initial.durable_state.physical_entities.values()
                }
                for item in pending:
                    if (
                        item.condition.mode != "attained"
                        or item.condition not in beat.physical_conditions
                    ):
                        raise ValueError("Physical attainment requires a declared beat goal")
                    ev = events_by_id.get(item.event_id)
                    ent = entities_by_key.get(item.condition.entity_key)
                    if ev is None or ent is None:
                        raise ValueError("Physical attainment requires matching transition receipt")
                    matched = any(
                        r.change_kind == "transition"
                        and r.entity_id == ent.entity_id
                        and r.key == item.condition.entity_key
                        and r.dimension == item.condition.dimension
                        and r.to_state == item.condition.state
                        for r in ev.physical_changes
                    )
                    if not matched:
                        raise ValueError("Physical attainment requires matching transition receipt")
                    if item.condition not in beat.attained_conditions:
                        beat.attained_conditions.append(item.condition)
                    if ev.event_id not in beat.evidence_event_ids:
                        beat.evidence_event_ids.append(ev.event_id)
    _validate_front_full(draft, initial.durable_state, initial.character_ids)
    return draft


def _check_admission_events(
    revision: int,
    front_state: FrontState,
    durable_state: DurableState,
    character_ids: frozenset[ActorId],
    proposal: DirectorBeatProposal,
    context: DecisionContext,
    accepted_events: list[FrontEvent],
    step: int,
) -> None:
    _validate_front_full(front_state, durable_state, character_ids)
    if (revision, front_state.revision) != (context.game_revision, context.front_revision):
        raise ValueError("Stale decision proposal revision")
    if type(step) is not int or step < 1:
        raise ValueError("Invalid decision resolution turn")
    events = proposal.perception_events
    ledger = {event.event_id: event for event in front_state.events}
    if len(events) != len(accepted_events) or len(
        {event.event_id for event in accepted_events}
    ) != len(events):
        raise ValueError("Decision occurrences require exact accepted event order")
    for event, occurrence in zip(accepted_events, events, strict=True):
        if (
            ledger.get(event.event_id) != event
            or event.turn_number != step
            or event.event_kind != occurrence.kind
            or event.origin_front_id != context.owner_front_id
            or (
                context.owner_front_id is not None
                and context.owner_front_id not in event.affected_front_ids
            )
        ):
            raise ValueError("Decision occurrence is not an accepted local resolution")


def _stage_decision_requests(
    initial: StageDecisionRequests, *, new_id: Callable[[], str]
) -> FrontState:
    _check_admission_events(
        initial.revision,
        initial.front_state,
        initial.durable_state,
        initial.character_ids,
        initial.proposal,
        initial.context,
        initial.accepted_events,
        initial.step,
    )
    draft = deepcopy(initial.front_state)
    for item in initial.proposal.decision_requests:
        matches = [
            d
            for d in draft.decisions
            if d.status == "pending"
            and d.front_id in {initial.context.owner_front_id, None}
            and d.actor_id == item.actor_ref
            and d.question == item.question
        ]
        refs = [initial.accepted_events[idx].event_id for idx in item.depends_on_event_indices]
        if matches:
            if any(d.front_id != initial.context.owner_front_id for d in matches):
                raise ValueError("Decision request conflicts with an existing global question")
            if len(matches) != 1 or matches[0].depends_on != refs:
                raise ValueError("Existing decision request has conflicting dependencies")
            continue
        draft.decisions.append(
            PendingDecision(
                decision_id=new_id(),
                front_id=initial.context.owner_front_id,
                actor_id=item.actor_ref,
                question=item.question,
                depends_on=refs,
                status="pending",
                resolution_event_id=None,
                reason="",
            )
        )
    _validate_front_full(draft, initial.durable_state, initial.character_ids)
    return draft


def _prepare_decision_responses(initial: PrepareDecisionResponses) -> PreparedDecisionResponses:
    _check_admission_events(
        initial.revision,
        initial.front_state,
        initial.durable_state,
        initial.character_ids,
        initial.proposal,
        initial.context,
        initial.accepted_events,
        initial.step,
    )
    allowed = {actor_id for actor_id, _ in initial.context.actors}
    if initial.responding_actor_id is not None and initial.responding_actor_id not in allowed:
        raise ValueError("Unknown or out-of-scope responding actor")
    captured = {item.decision_id: item for item in initial.context.pending}
    if initial.responding_to is not None and (
        initial.responding_to not in captured
        or initial.responding_actor_id != captured[initial.responding_to].actor_id
    ):
        raise ValueError("Response link requires its captured recipient decision")
    draft = deepcopy(initial.front_state)
    required_generated: set[ActorId] = set()
    for item in initial.proposal.decision_responses:
        matches = [
            d
            for d in initial.context.pending
            if d.actor_id == item.actor_ref and d.question == item.question
        ]
        if len(matches) != 1:
            raise ValueError("Response requires one exact captured pending question")
        pending = matches[0]
        if not (
            initial.responding_to == pending.decision_id
            and initial.responding_actor_id == pending.actor_id
        ):
            required_generated.add(pending.actor_id)
        live = next((d for d in draft.decisions if d.decision_id == pending.decision_id), None)
        if (
            live is None
            or live.status != "pending"
            or live.actor_id != pending.actor_id
            or live.front_id != pending.front_id
            or live.question != pending.question
            or tuple(live.depends_on) != pending.depends_on
        ):
            raise ValueError("Captured pending decision was changed or invalidated")
        event_ids = {ev.event_id for ev in draft.events}
        decisions = {d.decision_id: d for d in draft.decisions}
        if any(
            ref not in event_ids and (ref not in decisions or decisions[ref].status != "answered")
            for ref in pending.depends_on
        ):
            raise ValueError("Decision response has unresolved dependencies")
        live.status = "answered"
        live.resolution_event_id = initial.accepted_events[item.resolution_event_index].event_id
    _validate_front_full(draft, initial.durable_state, initial.character_ids)
    return PreparedDecisionResponses(
        initial.revision,
        deepcopy(initial.front_state),
        draft,
        frozenset(allowed),
        frozenset(required_generated),
    )


def _attest_decision_responses(initial: AttestDecisionResponses) -> FrontState:
    if (
        initial.revision != initial.prepared.game_revision
        or initial.front_state != initial.prepared.before
    ):
        raise ValueError("Prepared decision response state changed before attestation")
    if not initial.generated_actor_ids <= initial.prepared.allowed_actor_ids:
        raise ValueError("Unknown or out-of-scope responding actor")
    if not initial.prepared.required_generated_actor_ids <= initial.generated_actor_ids:
        raise ValueError("Decision answer lacks an actual linked response or generated actor")
    return deepcopy(initial.prepared.after)


def _select_round(initial: SelectRound) -> RoundSelection:
    """Ref front_scheduler.select_round 92-202: stable front order, rotating ties.

    Requests are explicit declarations, never inferred from prose. Control ownership
    stays program-only: a round stops before any candidate routing the controlled actor.
    """
    state = initial.front_state
    character_ids = initial.character_ids
    controlled = initial.controlled_actor_ids
    _validate_scheduler_state(state, character_ids, initial.fact_references)
    if initial.accepted_resolutions < 0 or initial.operational_budget < 1:
        raise ValueError("Invalid operational resolution budget")
    if not controlled <= character_ids:
        raise ValueError("Unknown controlled actor")
    fronts = {front.front_id: front for front in state.fronts}
    responding_to = initial.responding_to
    if responding_to is not None and not any(
        decision.decision_id == responding_to
        and decision.status == "pending"
        and decision.actor_id in controlled
        for decision in state.decisions
    ):
        raise ValueError("Response must identify the controlled actor's pending decision")
    priorities: dict[str | None, int] = {}
    actors: dict[str | None, set[ActorId]] = {}
    for priority, requests in ((0, initial.external_requests), (2, initial.scheduled_requests)):
        for request in requests:
            front = fronts.get(request.front_id) if request.front_id is not None else None
            if request.front_id is not None and (front is None or front.status != "active"):
                raise ValueError("Request requires an active known front")
            if request.actor_id is not None and (
                request.actor_id not in character_ids
                if front is None
                else request.actor_id not in front.participants
            ):
                raise ValueError("Request actor must belong to its front")
            if _dependencies_ready(state, request.depends_on):
                priorities[request.front_id] = min(priorities.get(request.front_id, 2), priority)
                linked_external_response = priority == 0 and any(
                    decision.decision_id == responding_to
                    and decision.front_id == request.front_id
                    and decision.actor_id == request.actor_id
                    for decision in state.decisions
                )
                if request.actor_id is not None and not linked_external_response:
                    actors.setdefault(request.front_id, set()).add(request.actor_id)
    decisions: dict[str | None, list[str]] = {}
    for decision in state.decisions:
        if decision.status == "pending" and _dependencies_ready(state, tuple(decision.depends_on)):
            priorities[decision.front_id] = min(priorities.get(decision.front_id, 2), 1)
            decisions.setdefault(decision.front_id, []).append(decision.decision_id)
            if decision.decision_id != responding_to:
                actors.setdefault(decision.front_id, set()).add(decision.actor_id)
    events: dict[str | None, list[str]] = {}
    for event in state.events:
        for front_id in event.affected_front_ids:
            if fronts[front_id].status == "active" and front_id not in event.delivered_front_ids:
                priorities.setdefault(front_id, 2)
                events.setdefault(front_id, []).append(event.event_id)
    order: list[str | None] = [front.front_id for front in state.fronts]
    if state.scheduler_cursor is not None:
        offset = order.index(state.scheduler_cursor) + 1
        order = order[offset:] + order[:offset]
    if None in priorities:
        order.append(None)
    ordered = sorted((key for key in order if key in priorities), key=priorities.__getitem__)
    if not ordered:
        return RoundSelection(state.revision, (), StopReason.NOTHING_ELIGIBLE)
    if initial.accepted_resolutions >= initial.operational_budget:
        return RoundSelection(state.revision, (), StopReason.BUDGET_REACHED)
    candidates: list[RoundCandidate] = []
    remaining = initial.operational_budget - initial.accepted_resolutions
    for key in ordered:
        # State order, not request/completion order, owns canonical actor routing.
        actor_ids = tuple(
            actor
            for actor in (fronts[key].participants if key is not None else sorted(character_ids))
            if actor in actors.get(key, set())
        )
        returning = tuple(actor for actor in actor_ids if actor in controlled)
        if returning:
            return RoundSelection(
                state.revision, tuple(candidates), StopReason.CONTROLLED_ACTOR, returning
            )
        candidates.append(
            RoundCandidate(
                key,
                priorities[key],
                actor_ids,
                tuple(decisions.get(key, ())),
                tuple(events.get(key, ())),
            )
        )
        if len(candidates) == remaining:
            # Selection spends nothing; only the caller's admitted count exhausts budget.
            return RoundSelection(state.revision, tuple(candidates), None)
    return RoundSelection(state.revision, tuple(candidates), None)


def _acknowledgement_draft(initial: AcknowledgeDraft) -> FrontState:
    _validate_scheduler_state(initial.front_state, initial.character_ids, initial.fact_references)
    if initial.front_state.revision != initial.selection.revision:
        raise ValueError("Stale scheduler round")
    candidates = {c.front_id: c for c in initial.selection.candidates}
    if not initial.accepted_front_ids <= candidates.keys():
        raise ValueError("Cannot acknowledge an uncaptured front")
    draft = deepcopy(initial.front_state)
    events = {event.event_id: event for event in draft.events}
    decisions = {decision.decision_id: decision for decision in draft.decisions}
    seen: set[str] = set()
    for response in initial.responses:
        decision = decisions.get(response.decision_id)
        event = events.get(response.resolution_event_id)
        if (
            decision is None
            or decision.status != "pending"
            or response.decision_id in seen
            or response.front_id not in initial.accepted_front_ids
            or decision.front_id != response.front_id
            or decision.actor_id != response.actor_id
            or response.decision_id not in candidates[response.front_id].decision_ids
            or event is None
            or (
                event.origin_front_id is not None
                if response.front_id is None
                else response.front_id not in event.affected_front_ids
            )
            or not _dependencies_ready(initial.front_state, tuple(decision.depends_on))
        ):
            raise ValueError(
                "Decision response requires its recipient/front and accepted resolution"
            )
        seen.add(response.decision_id)
        decision.status = "answered"
        decision.resolution_event_id = response.resolution_event_id
    for candidate in initial.selection.candidates:
        if candidate.front_id not in initial.accepted_front_ids:
            continue
        for event_id in candidate.event_ids:
            event = events.get(event_id)
            if event is None or candidate.front_id not in event.affected_front_ids:
                raise ValueError("Captured event was removed or rerouted")
            if candidate.front_id not in event.delivered_front_ids:
                event.delivered_front_ids.append(candidate.front_id)
        if candidate.front_id is not None:
            draft.scheduler_cursor = candidate.front_id
    _validate_scheduler_state(draft, initial.character_ids, initial.fact_references)
    return draft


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
            raise RuntimeError(f"Front-resolution step requires stage {stage}")

    def resolve(self, *, new_id: Callable[[], str]) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Front resolution requires input")
        match initial:
            case SelectRound():
                self.container.output = Output(selection=_select_round(initial))
            case AdmitFrontEvents():
                self.container.output = Output(events=_admit_front_events(initial, new_id=new_id))
            case StageFrontResolution():
                self.container.output = Output(front_state=_stage_front_resolution(initial))
            case StageDecisionRequests():
                self.container.output = Output(
                    front_state=_stage_decision_requests(initial, new_id=new_id)
                )
            case PrepareDecisionResponses():
                self.container.output = Output(prepared=_prepare_decision_responses(initial))
            case AttestDecisionResponses():
                self.container.output = Output(front_state=_attest_decision_responses(initial))
            case AcknowledgeDraft():
                self.container.output = Output(front_state=_acknowledgement_draft(initial))
        self.container.stage = "resolved"
        return self

    def materialize(self) -> Output:
        self._require("resolved")
        if self.container.output is None:
            raise RuntimeError("Front resolution has not completed")
        return self.container.output
