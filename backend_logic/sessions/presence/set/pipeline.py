from collections.abc import Callable
from copy import deepcopy
from typing import Self

from backend_logic.storage.files import FileStore
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.presence import run as reconciling
from backend_logic.world.fronts.presence.contracts import Input as FrontsInput
from backend_logic.world.scene.presence import run as admitting
from backend_logic.world.scene.presence.contracts import Input as PresenceInput

from ...errors import PresenceRevisionConflictError, SessionNotFoundError
from ...publish import run as publishing
from ...publish.contracts import Input as PublishInput
from ...state.history import PresenceEdit
from ...state.load import run as loading
from .container import Container, Stage
from .contracts import Clock, Input, Output, PresenceChangeLog, PresenceChangeRecord


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Set-presence step requires stage {stage}")

    def load(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Set-presence requires input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        if state.revision != initial.expected_revision:
            raise PresenceRevisionConflictError()
        self.container.state = state
        self.container.stage = "loaded"
        return self

    def admit_and_reconcile(self) -> Self:
        self._require("loaded")
        initial, state = self.container.input, self.container.state
        if initial is None or state is None:
            raise RuntimeError("Presence admission requires loaded state")
        admitted = admitting.run(
            PresenceInput(
                list(initial.present_characters),
                tuple(state.characters),
                state.control.controlled_character_id,
            )
        )
        fronts = reconciling.run(
            FrontsInput(state.front_state, frozenset(str(item) for item in admitted))
        )
        self.container.presence = admitted
        self.container.fronts = fronts
        self.container.stage = "admitted"
        return self

    def prepare(self, *, clock: Clock, new_edit_id: Callable[[], str]) -> Self:
        self._require("admitted")
        state, admitted, fronts = (
            self.container.state,
            self.container.presence,
            self.container.fronts,
        )
        if state is None or admitted is None or fronts is None:
            raise RuntimeError("Presence preparation requires reconciled fronts")
        before = list(state.scene.present_characters)
        entry = PresenceEdit(
            edit_id=new_edit_id(),
            created_at=clock(),
            origin="human",
            before=before,
            after=list(admitted),
            committed_revision=state.revision + 1,
            front_state_before=deepcopy(state.front_state),
            front_state_after=deepcopy(fronts),
        )
        candidate = deepcopy(state)
        candidate.scene.present_characters = list(admitted)
        candidate.front_state = fronts
        candidate.presence_edit_stack.append(entry)
        candidate.revision += 1
        self.container.before = before
        self.container.entry = entry
        self.container.candidate = candidate
        self.container.stage = "prepared"
        return self

    def publish(self, *, store: FileStore) -> Self:
        self._require("prepared")
        candidate = self.container.candidate
        if candidate is None:
            raise RuntimeError("Presence publication requires a prepared candidate")
        publishing.run(PublishInput(candidate, None), store=store)
        self.container.stage = "published"
        return self

    def record_log(self, *, log: PresenceChangeLog) -> Self:
        self._require("published")
        before, admitted, entry, candidate = (
            self.container.before,
            self.container.presence,
            self.container.entry,
            self.container.candidate,
        )
        if before is None or admitted is None or entry is None or candidate is None:
            raise RuntimeError("Presence logging requires a published edit")
        changed_ids = [
            ActorId(item) for item in sorted({str(x) for x in before} ^ {str(x) for x in admitted})
        ]
        log.record(
            PresenceChangeRecord(
                candidate.session_id,
                entry.origin,
                changed_ids,
                candidate.revision,
                entry.edit_id,
                candidate.history.current_turn_number,
            )
        )
        self.container.output = Output(True, list(admitted), candidate.revision, entry.edit_id)
        return self

    def materialize(self) -> Output:
        self._require("published")
        if self.container.output is None:
            raise RuntimeError("Set-presence has not completed")
        return self.container.output
