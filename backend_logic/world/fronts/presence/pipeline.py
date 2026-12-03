from copy import deepcopy
from typing import Self

from ..contracts import FrontState, NarrativeFront, PendingDecision
from .container import Container
from .contracts import LEFT_THE_SCENE, Input


def _invalidate(decision: PendingDecision) -> None:
    decision.status = "invalidated"
    decision.reason = LEFT_THE_SCENE
    decision.resolution_event_id = None


def _suspend(front: NarrativeFront) -> None:
    # Source narrative_fronts.suspend_front, reached only for an active front.
    front.status = "suspended"
    for beat in front.beats:
        if beat.status == "active":
            beat.status = "suspended"


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def reconcile(self) -> Self:
        """Remove absent actors; never reassign, reactivate or import a conversation.

        Source order: front-less pending decisions of absent actors first, then each open
        front loses its absent participants and their pending decisions on it, and an
        active front left without participants is suspended.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Front reconciliation requires input")
        draft = deepcopy(initial.fronts)
        present = initial.present
        for decision in draft.decisions:
            if (
                decision.status == "pending"
                and decision.front_id is None
                and decision.actor_id not in present
            ):
                _invalidate(decision)
        for front in draft.fronts:
            if front.status == "closed":
                continue
            removed = set(front.participants) - present
            if not removed:
                continue
            front.participants = [actor for actor in front.participants if actor not in removed]
            for decision in draft.decisions:
                if (
                    decision.status == "pending"
                    and decision.front_id == front.front_id
                    and decision.actor_id in removed
                ):
                    _invalidate(decision)
            if not front.participants and front.status == "active":
                _suspend(front)
        self.container.draft = draft
        self.container.reconciled = True
        return self

    def advance_revision(self) -> Self:
        """One front revision for any change at all, none for an identical result."""
        initial, draft = self.container.input, self.container.draft
        if initial is None or draft is None or not self.container.reconciled:
            raise RuntimeError("Front revision requires a reconciled draft")
        if draft != initial.fronts:
            draft.revision += 1
        return self

    def materialize(self) -> FrontState:
        if self.container.draft is None or not self.container.reconciled:
            raise RuntimeError("Front reconciliation has not completed")
        return self.container.draft
