from copy import deepcopy
from typing import Self

from ..contracts import FrontState
from ..validate import run as front_graph
from ..validate.contracts import Input as GraphInput
from .container import Container
from .contracts import Input


class Pipe:
    """Ref narrative_fronts.admit_front_transaction + _validated_front_transition."""

    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("Front admission requires input")
        return self.container.input

    def _accepted(self) -> FrontState:
        if self.container.accepted is None:
            raise RuntimeError("Front admission requires validated graphs")
        return self.container.accepted

    def check_revisions(self) -> Self:
        initial = self._input()
        # type() rather than isinstance: bool is an int subclass and is not a token.
        if type(initial.expected_revision) is not int or initial.expected_revision < 0:
            raise ValueError("Invalid expected front revision")
        if type(initial.expected_draft_revision) is not int or initial.expected_draft_revision < 0:
            raise ValueError("Invalid expected draft front revision")
        if (
            initial.current.revision != initial.expected_revision
            or initial.draft.revision != initial.expected_draft_revision
        ):
            raise ValueError("Stale front transaction")
        self.container.revisions_checked = True
        return self

    def validate_graphs(self) -> Self:
        if not self.container.revisions_checked:
            raise RuntimeError("Front graphs require checked revisions")
        initial = self._input()
        front_graph.run(GraphInput(initial.current, initial.character_ids, initial.fact_references))
        accepted = deepcopy(initial.draft)
        front_graph.run(GraphInput(accepted, initial.character_ids, initial.fact_references))
        self.container.accepted = accepted
        self.container.current_fronts = {f.front_id: f for f in initial.current.fronts}
        self.container.accepted_fronts = {f.front_id: f for f in accepted.fronts}
        self.container.graphs_checked = True
        return self

    def check_fronts(self) -> Self:
        if not self.container.graphs_checked:
            raise RuntimeError("Front history requires validated graphs")
        for front_id, front in self.container.current_fronts.items():
            proposed = self.container.accepted_fronts.get(front_id)
            if proposed is None:
                raise ValueError("Accepted front history cannot be erased")
            if front.status == "closed" and proposed.status != "closed":
                raise ValueError("Closed front cannot be reopened")
        self.container.fronts_checked = True
        return self

    def check_beats(self) -> Self:
        if not self.container.fronts_checked:
            raise RuntimeError("Beat history requires checked fronts")
        current_fronts = self.container.current_fronts
        accepted_fronts = self.container.accepted_fronts
        current_beats = {
            beat.beat_id: (front.front_id, beat)
            for front in current_fronts.values()
            for beat in front.beats
        }
        accepted_beats = {
            beat.beat_id: (front.front_id, beat)
            for front in accepted_fronts.values()
            for beat in front.beats
        }
        transferred = self.container.transferred_effects
        for beat_id, (owner_id, beat) in current_beats.items():
            entry = accepted_beats.get(beat_id)
            if entry is None:
                raise ValueError("Accepted beat history cannot be erased")
            proposed_owner, proposed = entry
            if beat.status in {"completed", "abandoned", "replaced"} and (
                proposed_owner != owner_id or proposed != beat
            ):
                raise ValueError("Terminal beat disposition cannot be rewritten")
            if proposed_owner != owner_id:
                if accepted_fronts[owner_id].status != "closed" or proposed_owner in current_fronts:
                    raise ValueError("Beat ownership transfer requires redistribution")
                for event_id in beat.evidence_event_ids:
                    transferred.setdefault(event_id, set()).add(proposed_owner)
            if (
                proposed.objective != beat.objective
                or proposed.exit_condition != beat.exit_condition
                or proposed.budget_resolutions != beat.budget_resolutions
            ):
                raise ValueError("Planned beat identity requires an explicit replacement beat")
            if not set(beat.evidence_event_ids) <= set(proposed.evidence_event_ids):
                raise ValueError("Accepted beat evidence cannot be erased")
            if proposed.physical_conditions != beat.physical_conditions:
                raise ValueError("Planned physical conditions require an explicit replacement beat")
            if proposed.resolutions_elapsed < beat.resolutions_elapsed:
                raise ValueError("Accepted resolution count cannot regress")
            if not all(c in proposed.attained_conditions for c in beat.attained_conditions):
                raise ValueError("Accepted physical attainment cannot be erased")
        self.container.beats_checked = True
        return self

    def check_events(self) -> Self:
        if not self.container.beats_checked:
            raise RuntimeError("Event history requires checked beats")
        current = self._input().current
        accepted = {event.event_id: event for event in self._accepted().events}
        transferred = self.container.transferred_effects
        for event in current.events:
            proposed = accepted.get(event.event_id)
            if proposed is None or proposed.origin_front_id != event.origin_front_id:
                raise ValueError("Accepted event provenance cannot be erased or rewritten")
            if (
                proposed.event_kind != event.event_kind
                or proposed.physical_changes != event.physical_changes
                or proposed.content != event.content
                or proposed.public_reference != event.public_reference
                or proposed.witness_ids != event.witness_ids
                or proposed.turn_number != event.turn_number
            ):
                raise ValueError("Accepted event payload cannot be rewritten")
            # Redistribution may extend affected fronts when evidence ownership moves.
            # Deliveries are acknowledgements, not payload edits, and only grow.
            if not set(event.affected_front_ids) <= set(proposed.affected_front_ids):
                raise ValueError("Accepted event effects cannot be erased")
            extensions = set(proposed.affected_front_ids) - set(event.affected_front_ids)
            if not extensions <= transferred.get(event.event_id, set()):
                raise ValueError("Accepted event effects can only extend through evidence transfer")
            if not set(event.delivered_front_ids) <= set(proposed.delivered_front_ids):
                raise ValueError("Accepted event delivery cannot be erased")
        self.container.events_checked = True
        return self

    def check_decisions(self) -> Self:
        if not self.container.events_checked:
            raise RuntimeError("Decision history requires checked events")
        accepted = {d.decision_id: d for d in self._accepted().decisions}
        for decision in self._input().current.decisions:
            proposed = accepted.get(decision.decision_id)
            if proposed is None or (
                proposed.actor_id != decision.actor_id
                or proposed.question != decision.question
                or proposed.depends_on != decision.depends_on
            ):
                raise ValueError("Accepted decision identity and dependencies cannot be rewritten")
            if decision.status != "pending" and proposed != decision:
                raise ValueError("Terminal decision cannot be rewritten")
        self.container.decisions_checked = True
        return self

    def materialize(self) -> FrontState:
        if not self.container.decisions_checked:
            raise RuntimeError("Front admission requires every transition check")
        accepted = self._accepted()
        accepted.revision = self._input().current.revision + 1
        return accepted
