from typing import Self

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text import run as projecting
from backend_logic.world.characters.identity.text.contracts import Input as TextInput

from ...contracts import ReaderHistory
from .container import Container
from .contracts import Input, VisibleRecord


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_visible(self) -> Self:
        """Source reader_state119–129/models270–278 with schema34 historical authors.

        Require input; validate history; fill visible in group/record order, inheriting
        input.turn_number. Discard author absent from scope.canonical_names unless
        Narrator. Thought ONLY author==viewer, even if explicit audience contains
        viewer; other rows permit audience=None, viewer membership OR authorship.
        Never use current control, snapshots or roster to infer authors/visibility.
        Empty groups yield no row. No text projection before this selection.
        No mutation or visibility widening. VisibleRecord remains private local data.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Reader visibility requires history and scope")
        initial.history.validate()
        viewer = initial.scope.viewer.routing_id
        visible: list[VisibleRecord] = []
        for group in initial.history.inputs:
            for record in group.records:
                author = record.speaker
                if author not in initial.scope.canonical_names and author != "Narrator":
                    continue
                if record.content_type == "thought":
                    if author != viewer:
                        continue
                elif (
                    record.audience is not None
                    and viewer not in record.audience
                    and author != viewer
                ):
                    continue
                visible.append(VisibleRecord(group.turn_number, record))
        self.container.visible = visible
        return self

    def project_records(self) -> Self:
        initial, visible = self.container.input, self.container.visible
        if initial is None or visible is None:
            raise RuntimeError("Reader history requires visibility selection")
        scope = initial.scope
        eligible = set(scope.present) | {scope.viewer.routing_id}
        output: list[ReaderHistory] = []
        for item in visible:
            record = item.record
            audience: list[str] | None = None
            if record.audience is not None:
                audience = []
                seen: set[ActorId] = set()
                for actor in record.audience:
                    if actor in eligible and actor not in seen:
                        audience.append(scope.labels[actor])
                        seen.add(actor)
            output.append(
                ReaderHistory(
                    item.turn_number,
                    "Narrator" if record.speaker == "Narrator" else scope.labels[record.speaker],
                    None if record.speaker == "Narrator" else record.speaker,
                    projecting.run(
                        TextInput(
                            record.content,
                            scope.canonical_names,
                            scope.people,
                            scope.viewer.routing_id,
                            "prose",
                        )
                    ),
                    record.content_type,
                    audience,
                    record.audience_origin,
                    record.input_transformed,
                )
            )
        self.container.output = output
        return self

    def materialize(self) -> list[ReaderHistory]:
        if self.container.output is None:
            raise RuntimeError("Reader history projection has not completed")
        return self.container.output
