from typing import Self

from backend_logic.roles.director.prompts.user.prepare.contracts import GlobalHistory

from .container import Container
from .contracts import HistoryEntry, Input, UserHistory


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def copy_history(self) -> Self:
        """Require empty/input; keep prefix.lines identity; snapshot HistoryEntry tuple."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("History copy requires empty stage and input")
        if isinstance(initial.history, GlobalHistory):
            self.container.entries = tuple(
                HistoryEntry(
                    item.turn_number,
                    record.speaker,
                    record.content_type,
                    record.content,
                    None if record.audience is None else tuple(record.audience),
                )
                for item in initial.history.inputs.inputs
                for record in item.records
            )
        else:
            self.container.entries = tuple(
                HistoryEntry(
                    row.turn_number,
                    row.record.speaker,
                    row.record.content_type,
                    row.record.content,
                    row.record.audience,
                )
                for row in initial.history.rows
            )
        self.container.lines = initial.prefix.lines
        self.container.stage = "copied"
        return self

    def render_history(self) -> Self:
        """Require copied; append HISTORY section with public speakers and audiences."""
        initial = self.container.input
        lines = self.container.lines
        entries = self.container.entries
        if (
            self.container.stage != "copied"
            or initial is None
            or lines is None
            or entries is None
            or lines is not initial.prefix.lines
        ):
            raise RuntimeError("History rendering requires copied stage and intermediates")
        lines.append("HISTORY:")
        if entries:
            for entry in entries:
                label = (
                    "Narrator"
                    if entry.speaker == "Narrator"
                    else initial.references.public(entry.speaker)
                )
                if entry.content_type == "thought":
                    lines.append(
                        f"  Turn {entry.turn_number}"
                        " | TYPE=PRIVATE THOUGHT (only you perceive this; no character does)"
                        f" | SPEAKER={label}: {entry.content}"
                    )
                    continue
                if entry.audience is None:
                    marker = ""
                else:
                    hearers = ", ".join(initial.references.public(cid) for cid in entry.audience)
                    marker = f" [WHISPERED, perceived only by: {hearers}]"
                lines.append(
                    f"  Turn {entry.turn_number} | TYPE={entry.content_type}{marker}"
                    f" | SPEAKER={label}: {entry.content}"
                )
        else:
            lines.append("  (none, first turn)")
        lines.append("")
        self.container.stage = "history"
        return self

    def render_events(self) -> Self:
        """Require history; append ACCEPTED FRONT EVENTS section only for local scope."""
        initial = self.container.input
        lines = self.container.lines
        if (
            self.container.stage != "history"
            or initial is None
            or lines is None
            or self.container.entries is None
            or lines is not initial.prefix.lines
        ):
            raise RuntimeError("Event rendering requires history stage and intermediates")
        if not isinstance(initial.history, GlobalHistory):
            lines.append("ACCEPTED FRONT EVENTS (confirmed occurrences, not raw global narration):")
            lines.extend(initial.event_lines or ("  (none within the history window)",))
            lines.append("")
        self.container.stage = "events"
        return self

    def materialize(self) -> UserHistory:
        if (
            self.container.stage != "events"
            or self.container.input is None
            or self.container.lines is None
            or self.container.lines is not self.container.input.prefix.lines
        ):
            raise RuntimeError("User history has not completed")
        return UserHistory(self.container.lines)
