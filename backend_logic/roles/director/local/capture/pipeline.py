from copy import deepcopy
from typing import Self

from backend_logic.roles.director.planning.direction.describe import run as describing
from backend_logic.roles.director.planning.direction.describe.contracts import (
    Input as DirectionInput,
)
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.history.validate import run as validating_history
from backend_logic.roles.director.references.history.validate.contracts import Input as HistoryInput

from .container import Container, Selection
from .contracts import CapturedActor, CapturedHistoryRow, CapturedRecord, Input, LocalContext


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_owner(self) -> Self:
        """None rejects selected work then returns unscoped; otherwise require active owner."""
        if self.container.input is None:
            raise RuntimeError("Local owner selection requires input")
        initial = self.container.input
        if initial.front_id is None:
            if initial.selected_event_ids:
                raise ValueError("Unscoped Director context cannot receive front events")
        else:
            self.container.owner = next(
                (
                    front
                    for front in initial.front_state.fronts
                    if front.front_id == initial.front_id
                ),
                None,
            )
            if self.container.owner is None or self.container.owner.status != "active":
                raise ValueError("Director context requires a known active front")
        self.container.owner_selected = True
        return self

    def capture_references(self) -> Self:
        if (
            self.container.input is None
            or not self.container.owner_selected
            or self.container.owner is None
        ):
            raise RuntimeError("Local references require selected active owner")
        self.container.references = references.run(
            ReferenceInput(self.container.input.characters, self.container.input.scene)
        )
        return self

    def validate_history(self) -> Self:
        """Require references; validate ALL stable speakers/audiences before filtering."""
        if self.container.input is None or self.container.references is None:
            raise RuntimeError("Local history validation requires references")
        validating_history.run(
            HistoryInput(self.container.references, self.container.input.history)
        )
        self.container.history_checked = True
        return self

    def capture_actors(self) -> Self:
        """Require checked history; capture participant personalities/moods in owner order."""
        if (
            self.container.input is None
            or self.container.owner is None
            or not self.container.history_checked
        ):
            raise RuntimeError("Local actors require checked history and owner")
        self.container.participants = frozenset(self.container.owner.participants)
        self.container.actors = tuple(
            CapturedActor(
                identity,
                self.container.input.characters[identity].mind.personality,
                self.container.input.characters[identity].mind.current_mood,
            )
            for identity in self.container.owner.participants
        )
        return self

    def select_history(self) -> Self:
        """Require actors; participant rows or nonthought with exact historical audience.

        No Narrator/narration, current-presence hearing or Source Player fallback.
        Store selected records grouped by source input; do not clone anchors yet.
        """
        if self.container.input is None or self.container.actors is None:
            raise RuntimeError("Local history selection requires actors")
        for item in self.container.input.history.inputs:
            self.container.record_buffer = []
            for record in item.records:
                if record.speaker == "Narrator" or record.content_type == "narration":
                    continue
                audience = (
                    item.before.scene.present_characters
                    if record.audience is None
                    else record.audience
                )
                if record.speaker in self.container.participants or (
                    record.content_type != "thought"
                    and self.container.participants.intersection(audience)
                ):
                    self.container.record_buffer.append(
                        CapturedRecord(
                            record.speaker,
                            record.content,
                            record.content_type,
                            record.input_transformed,
                            None if record.audience is None else tuple(record.audience),
                            record.audience_origin,
                        )
                    )
            if self.container.record_buffer:
                self.container.selections.append(
                    Selection(item, tuple(self.container.record_buffer))
                )
        self.container.history_selected = True
        return self

    def validate_events(self) -> Self:
        """Require history selection; selected IDs unique, accepted, affecting owner."""
        if (
            self.container.input is None
            or self.container.owner is None
            or not self.container.history_selected
        ):
            raise RuntimeError("Local event validation requires selected history")
        self.container.events = {
            event.event_id: event for event in self.container.input.front_state.events
        }
        self.container.selected_ids = set(self.container.input.selected_event_ids)
        if len(self.container.selected_ids) != len(self.container.input.selected_event_ids) or any(
            identity not in self.container.events
            or self.container.owner.front_id
            not in self.container.events[identity].affected_front_ids
            for identity in self.container.selected_ids
        ):
            raise ValueError("Selected Director events must be accepted events affecting the owner")
        self.container.events_checked = True
        return self

    def capture_events(self) -> Self:
        """Require accepted selection; LOCAL precedence, delivered/selected RECEIVED.

        Public witnesses only; selected indexes address final retained line order.
        """
        if (
            self.container.input is None
            or self.container.owner is None
            or self.container.references is None
            or not self.container.events_checked
        ):
            raise RuntimeError("Local event capture requires accepted selection and references")
        for event in self.container.input.front_state.events:
            owned = event.origin_front_id == self.container.owner.front_id
            received = self.container.owner.front_id in event.affected_front_ids and (
                self.container.owner.front_id in event.delivered_front_ids
                or event.event_id in self.container.selected_ids
            )
            if not owned and not received:
                continue
            witnesses = ", ".join(
                self.container.references.public(cid) for cid in event.witness_ids
            )
            role = "LOCAL" if owned else "RECEIVED"
            if event.event_id in self.container.selected_ids:
                self.container.selected_indexes.add(len(self.container.event_lines))
            self.container.event_lines.append(
                f"  Turn {event.turn_number} | {role} {event.event_kind} | "
                f"Witnesses: {witnesses or '(none)'} | {event.content}"
            )
        self.container.events_captured = True
        return self

    def detach_history(self) -> Self:
        """After event projection, deepcopy whole before once per selected input.

        Flatten selected records in input/record order while retaining that input's
        shared detached anchor and checkpoint. Preserve every typed snapshot field.
        """
        if not self.container.events_captured:
            raise RuntimeError("Local history detachment requires captured events")
        for selection in self.container.selections:
            self.container.current_snapshot = deepcopy(selection.source.before)
            for record in selection.records:
                self.container.history.append(
                    CapturedHistoryRow(
                        selection.source.turn_number,
                        self.container.current_snapshot,
                        selection.source.automatic_compaction_checkpoint_id,
                        record,
                    )
                )
        self.container.history_detached = True
        return self

    def capture_planning(self) -> Self:
        if (
            self.container.input is None
            or not self.container.history_detached
            or self.container.owner is None
        ):
            raise RuntimeError("Local planning requires detached local history")
        initial = self.container.input
        # S7 observes a second actual describe call, not reuse of probe planning.
        self.container.planning_lines = describing.run(
            DirectionInput(
                initial.direction, initial.front_state, initial.characters, initial.front_id
            )
        )
        return self

    def materialize(self) -> LocalContext | None:
        if self.container.input is None or not self.container.owner_selected:
            raise RuntimeError("Local capture requires owner selection")
        if self.container.input.front_id is None:
            if self.container.owner is not None or self.container.input.selected_event_ids:
                raise RuntimeError("Unscoped local capture cannot retain selected work")
            return None
        if (
            self.container.owner is None
            or self.container.references is None
            or not self.container.history_checked
            or self.container.actors is None
            or not self.container.history_selected
            or not self.container.events_checked
            or not self.container.events_captured
            or not self.container.history_detached
            or self.container.planning_lines is None
        ):
            raise RuntimeError("Local capture has not completed")
        return LocalContext(
            self.container.input.game_revision,
            self.container.input.front_state.revision,
            self.container.owner.front_id,
            self.container.owner.label,
            self.container.actors,
            tuple(self.container.history),
            tuple(self.container.event_lines),
            self.container.planning_lines,
            self.container.input.public_story_summary,
            frozenset(self.container.selected_indexes),
        )
