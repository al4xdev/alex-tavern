from typing import Self

from backend_logic.roles.director.local.window.unbounded import run as windowing
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.history.validate import run as validating_history
from backend_logic.roles.director.references.history.validate.contracts import Input as HistoryInput

from .container import Container
from .contracts import GlobalHistory, Input, LocalHistory, PreparedContext


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def capture_references(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("User preparation requires input")
        initial = self.container.input
        self.container.references = references.run(
            ReferenceInput(initial.characters, initial.scene)
        )
        return self

    def validate_history(self) -> Self:
        if self.container.input is None or self.container.references is None:
            raise RuntimeError("User history validation requires fresh references")
        validating_history.run(
            HistoryInput(self.container.references, self.container.input.history)
        )
        self.container.history_checked = True
        return self

    def prepare_global(self) -> Self:
        """Require checked history and no local; reject physical owner without local.

        Preserve global InputHistory/summary/direction aliases, empty events;
        populate the closed GlobalHistory branch and mark prepared.
        """
        initial = self.container.input
        if (
            initial is None
            or initial.local is not None
            or self.container.references is None
            or not self.container.history_checked
        ):
            raise RuntimeError("Global preparation requires checked history and no local context")
        if initial.physical is not None and initial.physical.owner_front_id is not None:
            raise ValueError("Local physical owner requires captured local Director context")
        self.container.history = GlobalHistory(initial.history)
        self.container.event_lines = ()
        self.container.story_summary = initial.story_summary
        self.container.direction_lines = initial.direction_lines
        self.container.prepared = True
        return self

    def validate_owner(self) -> Self:
        """Require checked history/local; compare four actual physical-owner fields.

        Missing physical or mismatch raises ValueError before windowing; on
        success mark owner_checked. This has nothing to do with human control.
        """
        initial = self.container.input
        if (
            initial is None
            or initial.local is None
            or self.container.references is None
            or not self.container.history_checked
        ):
            raise RuntimeError("Owner validation requires checked history and local context")
        local, physical = initial.local, initial.physical
        if physical is None or (
            local.game_revision,
            local.front_revision,
            local.owner_front_id,
            local.owner_front_reference,
        ) != (
            physical.game_revision,
            physical.front_revision,
            physical.owner_front_id,
            physical.owner_front_reference,
        ):
            raise ValueError("Local Director context must match the captured physical owner")
        self.container.owner_checked = True
        return self

    def capture_window(self) -> Self:
        if (
            self.container.input is None
            or self.container.input.local is None
            or not self.container.history_checked
            or not self.container.owner_checked
        ):
            raise RuntimeError("Local window requires validated history and owner")
        self.container.window = windowing.run(self.container.input.local)
        return self

    def prepare_local(self) -> Self:
        """Require local/checked owner/window; wrap actual window list as LocalHistory.

        Retain actual event tuple and local summary/planning tuple; mark prepared.
        D uses immutable planning tuples, not Source's extra mutable list copy.
        """
        initial, window = self.container.input, self.container.window
        if (
            initial is None
            or initial.local is None
            or self.container.references is None
            or not self.container.history_checked
            or not self.container.owner_checked
            or window is None
        ):
            raise RuntimeError("Local preparation requires checked history, owner and window")
        self.container.history = LocalHistory(window.history)
        self.container.event_lines = window.event_lines
        self.container.story_summary = initial.local.public_story_summary
        self.container.direction_lines = initial.local.planning_lines
        self.container.prepared = True
        return self

    def materialize(self) -> PreparedContext:
        if (
            self.container.input is None
            or self.container.references is None
            or not self.container.history_checked
            or self.container.history is None
            or self.container.event_lines is None
            or self.container.story_summary is None
            or not self.container.prepared
        ):
            raise RuntimeError("User context preparation has not completed")
        return PreparedContext(
            self.container.references,
            self.container.history,
            self.container.event_lines,
            self.container.story_summary,
            self.container.direction_lines,
            self.container.input.extra_context,
        )
