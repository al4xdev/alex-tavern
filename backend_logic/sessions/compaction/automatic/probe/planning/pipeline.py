from typing import Self

from backend_logic.roles.director.planning import run as planning
from backend_logic.roles.director.planning.contracts import Input as PlanningInput
from backend_logic.roles.director.planning.decisions.capture.contracts import Input as CaptureInput
from backend_logic.sessions.turn.draft.contracts import InputDraft

from .container import Container
from .contracts import PlannedProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_actor(self) -> Self:
        """Registered force first, else controlled actor unless skip; no dispatch authority."""
        if self.container.input is None:
            raise RuntimeError("Probe planning requires input before actor selection")
        initial = self.container.input
        self.container.actor = next(
            (
                actor
                for actor in initial.state.characters
                if actor == initial.move.effective_force_speaker
            ),
            None,
        )
        if self.container.actor is None and not initial.move.routing.skip:
            self.container.actor = initial.state.control.controlled_character_id
        self.container.actor_selected = True
        return self

    def select_front(self) -> Self:
        """Require actor selection; unique active actor front, or first active when actor None.

        No fallback to first front when an actor has no front. Multiple active
        actor assignments fail before the role's whole-graph admission, as Source.
        """
        if self.container.input is None or not self.container.actor_selected:
            raise RuntimeError("Probe planning requires actor selection before front selection")
        if self.container.actor is None:
            self.container.front = next(
                (
                    front.front_id
                    for front in self.container.input.state.front_state.fronts
                    if front.status == "active"
                ),
                None,
            )
        else:
            self.container.matches = [
                front.front_id
                for front in self.container.input.state.front_state.fronts
                if front.status == "active" and self.container.actor in front.participants
            ]
            if len(self.container.matches) > 1:
                raise ValueError("Actor has multiple active front assignments")
            self.container.front = self.container.matches[0] if self.container.matches else None
        self.container.front_selected = True
        return self

    def capture_planning(self) -> Self:
        if self.container.input is None or not self.container.front_selected:
            raise RuntimeError("Probe planning requires selected focus")
        state = self.container.input.state
        self.container.planning = planning.run(
            PlanningInput(
                CaptureInput(
                    state.revision,
                    state.characters,
                    state.scene,
                    state.front_state,
                    state.durable_state,
                    self.container.front,
                ),
                state.direction,
                (),
            )
        )
        return self

    def materialize(self) -> PlannedProbe:
        if (
            self.container.input is None
            or not self.container.actor_selected
            or not self.container.front_selected
            or self.container.planning is None
        ):
            raise RuntimeError("Probe planning has not completed")
        return PlannedProbe(self.container.actor, self.container.front, self.container.planning)
