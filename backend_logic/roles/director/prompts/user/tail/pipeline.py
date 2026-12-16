from typing import Self

from .container import Container
from .contracts import Input, UserPrompt


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def render_direction(self) -> Self:
        """Require empty/input; keep scene.lines identity; append the Director-only direction."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Tail rendering requires empty stage and input")
        lines = initial.scene.lines
        self.container.lines = lines
        if initial.direction_lines:
            for direction_line in initial.direction_lines:
                lines.append(direction_line)
            lines.append("")
        self.container.stage = "direction"
        return self

    def render_hint(self) -> Self:
        """Require direction; append UPCOMING EVENT only for a non-blank stripped hint."""
        initial = self.container.input
        lines = self.container.lines
        if (
            self.container.stage != "direction"
            or initial is None
            or lines is None
            or lines is not initial.scene.lines
        ):
            raise RuntimeError("Hint rendering requires direction stage and intermediates")
        hint = initial.narrator_hint.strip()
        if hint:
            lines.append("UPCOMING EVENT (incorporate this into your narration):")
            lines.append(f"  {hint}")
            lines.append("")
        self.container.stage = "hint"
        return self

    def render_plugin(self) -> Self:
        """Require hint; append PLUGIN CONTEXT when plugins supplied lines."""
        initial = self.container.input
        lines = self.container.lines
        if (
            self.container.stage != "hint"
            or initial is None
            or lines is None
            or lines is not initial.scene.lines
        ):
            raise RuntimeError("Plugin rendering requires hint stage and intermediates")
        if initial.extra_context:
            lines.append("PLUGIN CONTEXT:")
            for context_line in initial.extra_context:
                lines.append(f"  {context_line}")
            lines.append("")
        self.container.stage = "plugin"
        return self

    def render_routing(self) -> Self:
        """Require plugin; append ROUTING CONSTRAINT for an explicit forced reference."""
        initial = self.container.input
        lines = self.container.lines
        if (
            self.container.stage != "plugin"
            or initial is None
            or lines is None
            or lines is not initial.scene.lines
        ):
            raise RuntimeError("Routing rendering requires plugin stage and intermediates")
        reference = initial.forced.public_reference
        if reference is not None:
            lines.append("ROUTING CONSTRAINT:")
            lines.append(f'  next_speakers is fixed as ["{reference}"].')
            if reference != "Narrator":
                lines.append(
                    "  perception_events must include what "
                    f"{reference} needs to react to right now."
                )
            lines.append("")
        self.container.stage = "routing"
        return self

    def join(self) -> Self:
        """Require routing; join the shared list with newlines into the user prompt."""
        lines = self.container.lines
        if self.container.stage != "routing" or lines is None:
            raise RuntimeError("Tail join requires routing stage and lines")
        self.container.prompt = UserPrompt("\n".join(lines))
        self.container.stage = "joined"
        return self

    def materialize(self) -> UserPrompt:
        if self.container.stage != "joined" or self.container.prompt is None:
            raise RuntimeError("User prompt tail has not completed")
        return self.container.prompt
