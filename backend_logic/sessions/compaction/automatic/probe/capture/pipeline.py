from typing import Self

from backend_logic.roles.director.local.capture import run as local
from backend_logic.roles.director.local.capture.contracts import Input as LocalInput
from backend_logic.roles.director.physical.capture import run as physical
from backend_logic.roles.director.physical.capture.contracts import Input as PhysicalInput
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..planning import run as planning
from .container import Container
from .contracts import CapturedProbe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputDraft) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def capture_planning(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Probe capture requires an isolated input draft")
        self.container.planning = planning.run(self.container.input)
        return self

    def capture_physical(self) -> Self:
        if self.container.input is None or self.container.planning is None:
            raise RuntimeError("Probe physical capture requires actual planning")
        state = self.container.input.state
        self.container.physical = physical.run(
            PhysicalInput(
                state.revision,
                state.characters,
                state.scene,
                state.front_state,
                state.durable_state,
                self.container.planning.focus_front,
            )
        )
        return self

    def select_local_events(self) -> Self:
        if (
            self.container.input is None
            or self.container.planning is None
            or self.container.physical is None
        ):
            raise RuntimeError("Local event selection requires planning and physical capture")
        self.container.selected_event_ids = tuple(
            event.event_id
            for event in self.container.input.state.front_state.events
            if self.container.planning.focus_front in event.affected_front_ids
            and self.container.planning.focus_front not in event.delivered_front_ids
        )
        return self

    def capture_local(self) -> Self:
        if (
            self.container.input is None
            or self.container.planning is None
            or self.container.physical is None
            or self.container.selected_event_ids is None
        ):
            raise RuntimeError("Local capture requires actual physical and event handoffs")
        state = self.container.input.state
        self.container.local = local.run(
            LocalInput(
                state.revision,
                state.characters,
                state.scene,
                state.front_state,
                state.history,
                state.direction,
                self.container.planning.focus_front,
                self.container.selected_event_ids,
                state.story_summary,
            )
        )
        if (self.container.planning.focus_front is None) != (self.container.local is None):
            raise RuntimeError("Local capture presence disagrees with selected focus")
        self.container.local_captured = True
        return self

    def materialize(self) -> CapturedProbe:
        if (
            self.container.planning is None
            or self.container.physical is None
            or not self.container.local_captured
        ):
            raise RuntimeError("Probe capture has not completed")
        return CapturedProbe(self.container.planning, self.container.physical, self.container.local)
