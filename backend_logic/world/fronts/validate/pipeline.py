from collections.abc import Sequence
from typing import Self

from backend_logic.world.physical.receipts import PhysicalCondition

from ..contracts import FrontBeat, FrontState, NarrativeFront, PendingDecision
from ..events.validate import run as validating
from ..events.validate.contracts import Input as EventInput
from ..events.validate.shape import run as shaping
from .container import Container
from .contracts import Input


def _strings(values: Sequence[str], subject: str) -> None:
    if type(values) is not list or any(type(value) is not str for value in values):
        raise ValueError(f"Invalid {subject}")


def _unique(values: Sequence[str], subject: str) -> None:
    if any(not value.strip() for value in values) or len(values) != len(set(values)):
        raise ValueError(f"Invalid or duplicate {subject}")


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate_shape(self) -> Self:
        """Check all declared shapes before counters or relational admission.

        Conditions intentionally check dimension/state as strings, matching Source;
        D closed vocabulary is a caller precondition, not physical admission here.
        """
        if self.container.input is None:
            raise RuntimeError("Graph shape requires input")
        state = self.container.input.state
        if type(state) is not FrontState:
            raise ValueError("Invalid front_state object")
        if type(state.revision) is not int:
            raise ValueError("Invalid type for front_state.revision")
        if type(state.fronts) is not list:
            raise ValueError("fronts must be an array")
        for front in state.fronts:
            if type(front) is not NarrativeFront:
                raise ValueError("Invalid front object")
            if any(
                type(value) is not str for value in (front.front_id, front.label, front.situation)
            ):
                raise ValueError("Invalid front text field")
            _strings(front.participants, "participants")
            if type(front.status) is not str or front.status not in (
                "active",
                "suspended",
                "closed",
            ):
                raise ValueError("Invalid front status")
            _strings(front.fact_references, "fact references")
            if type(front.beats) is not list:
                raise ValueError("beats must be an array")
            for beat in front.beats:
                if type(beat) is not FrontBeat:
                    raise ValueError("Invalid beat object")
                if any(
                    type(value) is not str
                    for value in (beat.beat_id, beat.objective, beat.exit_condition)
                ):
                    raise ValueError("Invalid beat text field")
                if type(beat.status) is not str or beat.status not in (
                    "active",
                    "completed",
                    "abandoned",
                    "replaced",
                    "suspended",
                ):
                    raise ValueError("Invalid beat status")
                _strings(beat.evidence_event_ids, "beat evidence")
                if (
                    type(beat.resolutions_elapsed) is not int
                    or type(beat.budget_resolutions) is not int
                ):
                    raise ValueError("Invalid beat counter type")
                for conditions in (beat.physical_conditions, beat.attained_conditions):
                    if type(conditions) is not list:
                        raise ValueError("conditions must be an array")
                    for condition in conditions:
                        if type(condition) is not PhysicalCondition:
                            raise ValueError("Invalid physical condition object")
                        if any(
                            type(value) is not str
                            for value in (
                                condition.entity_key,
                                condition.dimension,
                                condition.state,
                            )
                        ):
                            raise ValueError("Invalid physical condition string")
                        if type(condition.mode) is not str or condition.mode not in (
                            "current",
                            "attained",
                        ):
                            raise ValueError("Invalid physical condition mode")
                if type(beat.disposition_reason) is not str:
                    raise ValueError("Invalid beat disposition reason")
                _strings(beat.successor_ids, "beat successors")
        if type(state.events) is not list:
            raise ValueError("events must be an array")
        for event in state.events:
            shaping.run(event)
        if type(state.decisions) is not list:
            raise ValueError("decisions must be an array")
        for decision in state.decisions:
            if type(decision) is not PendingDecision:
                raise ValueError("Invalid decision object")
            if type(decision.decision_id) is not str:
                raise ValueError("Invalid decision identity")
            if decision.front_id is not None and type(decision.front_id) is not str:
                raise ValueError("Invalid decision owner")
            if type(decision.actor_id) is not str or type(decision.question) is not str:
                raise ValueError("Invalid decision actor/question")
            _strings(decision.depends_on, "decision dependencies")
            if type(decision.status) is not str or decision.status not in (
                "pending",
                "answered",
                "invalidated",
            ):
                raise ValueError("Invalid decision status")
            if (
                decision.resolution_event_id is not None
                and type(decision.resolution_event_id) is not str
            ):
                raise ValueError("Invalid decision resolution identity")
            if type(decision.reason) is not str:
                raise ValueError("Invalid decision reason")
        if state.scheduler_cursor is not None and type(state.scheduler_cursor) is not str:
            raise ValueError("Invalid scheduler cursor type")
        self.container.shape_checked = True
        return self

    def validate_counters(self) -> Self:
        if self.container.input is None or not self.container.shape_checked:
            raise RuntimeError("Counters require checked shape")
        state = self.container.input.state
        if state.revision < 0:
            raise ValueError("Negative front revision")
        for event in state.events:
            if event.turn_number < 0:
                raise ValueError("Negative event turn number")
        for front in state.fronts:
            for beat in front.beats:
                if not 1 <= beat.budget_resolutions <= 20:
                    raise ValueError("Invalid local beat budget")
                if beat.resolutions_elapsed < 0:
                    raise ValueError("Negative resolution budget")
        self.container.counters_checked = True
        return self

    def validate_identities(self) -> Self:
        """Early identities only; cursor follows dependencies, beat IDs follow fronts."""
        if self.container.input is None or not self.container.counters_checked:
            raise RuntimeError("Identities require checked counters")
        state = self.container.input.state
        _unique([front.front_id for front in state.fronts], "front ids")
        _unique([front.label for front in state.fronts], "public front labels")
        _unique([event.event_id for event in state.events], "event ids")
        _unique(
            [event.public_reference for event in state.events if event.public_reference],
            "public event references",
        )
        _unique([decision.decision_id for decision in state.decisions], "decision ids")
        self.container.identities_checked = True
        return self

    def validate_dependencies(self) -> Self:
        if self.container.input is None or not self.container.identities_checked:
            raise RuntimeError("Dependencies require checked identities")
        state = self.container.input.state
        self.container.decisions = {decision.decision_id: decision for decision in state.decisions}
        self.container.event_ids = {event.event_id for event in state.events}
        if self.container.event_ids & self.container.decisions.keys():
            raise ValueError("Ambiguous event/decision dependency identity")
        self.container.known_dependencies = (
            self.container.event_ids | self.container.decisions.keys()
        )
        self.container.dependency_incoming = dict.fromkeys(self.container.decisions, 0)
        self.container.dependents = {identity: [] for identity in self.container.decisions}
        for decision in state.decisions:
            if not decision.question.strip():
                raise ValueError("Decision requires a nonblank question")
            _unique(decision.depends_on, "decision dependencies")
            if not set(decision.depends_on) <= self.container.known_dependencies:
                raise ValueError("Unknown dependency reference")
            for dependency in decision.depends_on:
                if dependency in self.container.decisions:
                    self.container.dependency_incoming[decision.decision_id] += 1
                    self.container.dependents[dependency].append(decision.decision_id)
        self.container.dependency_ready = [
            identity for identity, count in self.container.dependency_incoming.items() if count == 0
        ]
        self.container.dependencies_visited = 0
        while self.container.dependency_ready:
            self.container.dependencies_visited += 1
            for identity in self.container.dependents[self.container.dependency_ready.pop()]:
                self.container.dependency_incoming[identity] -= 1
                if self.container.dependency_incoming[identity] == 0:
                    self.container.dependency_ready.append(identity)
        if self.container.dependencies_visited != len(self.container.decisions):
            raise ValueError("Cyclic decision dependencies")
        self.container.dependencies_checked = True
        return self

    def validate_decisions(self) -> Self:
        if self.container.input is None or not self.container.dependencies_checked:
            raise RuntimeError("Decisions require checked dependencies")
        state = self.container.input.state
        self.container.fronts = {front.front_id: front for front in state.fronts}
        self.container.events = {event.event_id: event for event in state.events}
        if (
            state.scheduler_cursor is not None
            and state.scheduler_cursor not in self.container.fronts
        ):
            raise ValueError("Unknown scheduler cursor")
        for decision in state.decisions:
            if decision.actor_id not in self.container.input.character_ids or (
                decision.front_id is not None and decision.front_id not in self.container.fronts
            ):
                raise ValueError("Unknown decision actor or front")
            if decision.status == "pending" and decision.front_id is not None:
                owner = self.container.fronts[decision.front_id]
                if owner.status == "closed" or decision.actor_id not in owner.participants:
                    raise ValueError("Orphan pending decision")
            elif decision.status == "answered":
                event = self.container.events.get(decision.resolution_event_id or "")
                if event is None:
                    raise ValueError("Answered decision requires accepted event")
                if (decision.front_id is None and event.origin_front_id is not None) or (
                    decision.front_id is not None
                    and decision.front_id not in event.affected_front_ids
                ):
                    raise ValueError("Answered decision requires its accepted owner resolution")
            elif decision.status == "invalidated" and not decision.reason.strip():
                raise ValueError("Invalidation requires a reason")
        self.container.decisions_checked = True
        return self

    def validate_events(self) -> Self:
        if self.container.input is None or not self.container.decisions_checked:
            raise RuntimeError("Events require checked decisions")
        state = self.container.input.state
        self.container.front_ids = {front.front_id for front in state.fronts}
        self.container.transition_ids = set()
        for event in state.events:
            validating.run(EventInput(event))
            for receipt in event.physical_changes:
                if receipt.transition_id is not None:
                    if receipt.transition_id in self.container.transition_ids:
                        raise ValueError("Duplicate physical transition identity in event ledger")
                    self.container.transition_ids.add(receipt.transition_id)
            _unique(event.affected_front_ids, "affected fronts")
            _unique(event.delivered_front_ids, "event delivery")
            _unique(event.witness_ids, "event witnesses")
            if not set(event.delivered_front_ids) <= set(event.affected_front_ids):
                raise ValueError("Event delivery exceeds affected fronts")
            if not set(event.witness_ids) <= self.container.input.character_ids:
                raise ValueError("Unknown event witness")
            if not set(event.affected_front_ids) <= self.container.front_ids:
                raise ValueError("Unknown affected front")
            if (
                event.origin_front_id is not None
                and event.origin_front_id not in self.container.front_ids
            ):
                raise ValueError("Unknown event origin")
        self.container.events_checked = True
        return self

    def validate_fronts(self) -> Self:
        if self.container.input is None or not self.container.events_checked:
            raise RuntimeError("Fronts require checked events")
        state = self.container.input.state
        self.container.events = {event.event_id: event for event in state.events}
        self.container.assignments = set()
        self.container.beat_ids = []
        for front in state.fronts:
            _unique(front.participants, "participants")
            _unique(front.fact_references, "fact references")
            if not set(front.participants) <= self.container.input.character_ids:
                raise ValueError("Unknown participant")
            if not set(front.fact_references) <= self.container.input.fact_references:
                raise ValueError("Unknown canonical fact")
            if front.status != "closed":
                if self.container.assignments.intersection(front.participants):
                    raise ValueError("Participant assigned to multiple fronts")
                self.container.assignments.update(front.participants)
            self.container.pending_beats = [
                beat for beat in front.beats if beat.status in {"active", "suspended"}
            ]
            if len(self.container.pending_beats) > 1:
                raise ValueError("Multiple pending beats in one front")
            if any(beat.status != front.status for beat in self.container.pending_beats):
                raise ValueError("Pending beat status must match its front")
            if front.status == "closed" and self.container.pending_beats:
                raise ValueError("Closed front retains pending beat")
            if front.status == "active" and not front.participants:
                raise ValueError("Empty front must be suspended or closed")
            for beat in front.beats:
                self.container.beat_ids.append(beat.beat_id)
                if len(beat.physical_conditions) != len(set(beat.physical_conditions)):
                    raise ValueError("Duplicate physical condition")
                if not set(beat.attained_conditions) <= set(beat.physical_conditions):
                    raise ValueError("Attainment must reference a planned condition")
                _unique(beat.evidence_event_ids, "beat evidence")
                _unique(beat.successor_ids, "beat successors")
                if beat.status in {"abandoned", "replaced"} and not beat.disposition_reason.strip():
                    raise ValueError("Beat disposition requires a reason")
                if beat.status == "replaced" and not beat.successor_ids:
                    raise ValueError("Replaced beat requires a successor")
                if beat.status in {"active", "suspended"} and beat.successor_ids:
                    raise ValueError("Pending beat cannot have successors")
                for event_id in beat.evidence_event_ids:
                    if (
                        event_id not in self.container.events
                        or front.front_id not in self.container.events[event_id].affected_front_ids
                    ):
                        raise ValueError(
                            "Evidence does not reference an event affecting this front"
                        )
                if beat.status == "completed" and not beat.evidence_event_ids:
                    raise ValueError("Completed beat requires accepted evidence")
        _unique(self.container.beat_ids, "beat owners")
        self.container.fronts_checked = True
        return self

    def validate_successors(self) -> Self:
        if self.container.input is None or not self.container.fronts_checked:
            raise RuntimeError("Successors require checked fronts")
        self.container.successors = {
            beat.beat_id: list(beat.successor_ids)
            for front in self.container.input.state.fronts
            for beat in front.beats
        }
        self.container.successor_incoming = dict.fromkeys(self.container.successors, 0)
        for beat_id, targets in self.container.successors.items():
            if not set(targets) <= self.container.successor_incoming.keys():
                raise ValueError("Unknown beat successor")
            if beat_id in targets:
                raise ValueError("Beat cannot succeed itself")
            for target in targets:
                self.container.successor_incoming[target] += 1
        self.container.successor_ready = [
            beat_id for beat_id, count in self.container.successor_incoming.items() if count == 0
        ]
        self.container.successors_visited = 0
        while self.container.successor_ready:
            self.container.successors_visited += 1
            for target in self.container.successors[self.container.successor_ready.pop()]:
                self.container.successor_incoming[target] -= 1
                if self.container.successor_incoming[target] == 0:
                    self.container.successor_ready.append(target)
        if self.container.successors_visited != len(self.container.successors):
            raise ValueError("Cyclic beat successors")
        self.container.successors_checked = True
        return self

    def materialize(self) -> None:
        if self.container.input is None or not all(
            (
                self.container.shape_checked,
                self.container.counters_checked,
                self.container.identities_checked,
                self.container.dependencies_checked,
                self.container.decisions_checked,
                self.container.events_checked,
                self.container.fronts_checked,
                self.container.successors_checked,
            )
        ):
            raise RuntimeError("Front graph validation has not completed")
