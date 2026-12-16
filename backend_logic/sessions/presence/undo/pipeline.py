from copy import deepcopy
from typing import Self

from backend_logic.storage.files import FileStore
from backend_logic.world.scene.presence import run as admitting
from backend_logic.world.scene.presence.contracts import Input as PresenceInput

from ...errors import SessionNotFoundError
from ...publish import run as publishing
from ...publish.contracts import Input as PublishInput
from ...state.admit import run as state_admitting
from ...state.admit.contracts import Input as AdmitInput
from ...state.encode import run as state_encoding
from ...state.load import run as loading
from .container import Container, Stage
from .contracts import (
    Input,
    NotRestored,
    Output,
    PresenceUndoLog,
    PresenceUndoRecord,
    Restored,
)

NO_EDIT_REASON = "No presence edit found."
DIVERGED_REASON = (
    "Presence or narrative fronts changed again since this edit; "
    "undo would overwrite a later change."
)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    @property
    def settled(self) -> bool:
        return self.container.stage == "settled"

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Presence-undo step requires stage {stage}")

    def load(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Presence-undo requires input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.state = state
        self.container.stage = "loaded"
        return self

    def prepare(self, *, log: PresenceUndoLog) -> Self:
        self._require("loaded")
        state = self.container.state
        if state is None:
            raise RuntimeError("Presence-undo preparation requires loaded state")
        stack = state.presence_edit_stack
        if not stack:
            log.record(
                PresenceUndoRecord(
                    state.session_id,
                    False,
                    NO_EDIT_REASON,
                    state.history.current_turn_number,
                )
            )
            self.container.output = NotRestored(False, NO_EDIT_REASON, 0)
            self.container.stage = "settled"
            return self
        entry = stack[-1]
        if (
            list(state.scene.present_characters) != entry.after
            or state.front_state != entry.front_state_after
        ):
            log.record(
                PresenceUndoRecord(
                    state.session_id,
                    False,
                    DIVERGED_REASON,
                    state.history.current_turn_number,
                )
            )
            self.container.output = NotRestored(False, DIVERGED_REASON, len(stack))
            self.container.stage = "settled"
            return self
        try:
            restored = admitting.run(
                PresenceInput(
                    [str(item) for item in entry.before],
                    tuple(state.characters),
                    state.control.controlled_character_id,
                )
            )
            draft = deepcopy(state)
            draft.scene.present_characters = restored
            draft.front_state = deepcopy(entry.front_state_before)
            draft.presence_edit_stack.pop()
            draft.revision += 1
            state_admitting.run(AdmitInput(draft))
            state_encoding.run(draft)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            reason = str(error)
            log.record(
                PresenceUndoRecord(
                    state.session_id, False, reason, state.history.current_turn_number
                )
            )
            self.container.output = NotRestored(False, reason, len(stack))
            self.container.stage = "settled"
            return self
        self.container.restored_presence = restored
        self.container.draft = draft
        self.container.stage = "prepared"
        return self

    def publish(self, *, store: FileStore) -> Self:
        self._require("prepared")
        draft = self.container.draft
        if draft is None:
            raise RuntimeError("Presence-undo publication requires a prepared draft")
        publishing.run(PublishInput(draft, None), store=store)
        self.container.stage = "published"
        return self

    def record_log(self, *, log: PresenceUndoLog) -> Self:
        self._require("published")
        draft, restored = self.container.draft, self.container.restored_presence
        if draft is None or restored is None:
            raise RuntimeError("Presence-undo logging requires a published draft")
        log.record(
            PresenceUndoRecord(draft.session_id, True, "", draft.history.current_turn_number)
        )
        self.container.output = Restored(
            True, list(restored), draft.revision, len(draft.presence_edit_stack)
        )
        self.container.stage = "settled"
        return self

    def materialize(self) -> Output:
        if not self.settled or self.container.output is None:
            raise RuntimeError("Presence-undo has not finished")
        return self.container.output
