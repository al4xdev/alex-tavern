from collections.abc import Callable
from copy import deepcopy
from typing import Self

from backend_logic.presentation.contracts import OutputContext, OutputFilter
from backend_logic.storage.files import FileStore
from backend_logic.world.fronts.presence import run as reconciling
from backend_logic.world.fronts.presence.contracts import Input as FrontsInput
from backend_logic.world.scene.presence import run as presence_admitting
from backend_logic.world.scene.presence.contracts import Input as PresenceInput

from ..errors import PresenceRevisionConflictError, SessionNotFoundError
from ..publish import run as publishing
from ..publish.contracts import Input as PublishInput
from ..reader.present import run as presenting
from ..reader.project import run as projecting
from ..reader.project.contracts import Input as ProjectionInput
from ..state.admit import run as state_admitting
from ..state.admit.contracts import Input as AdmitInput
from ..state.contracts import ControlOwnership
from ..state.load import run as loading
from .container import Container, Stage
from .contracts import (
    Input,
    Output,
    PresetLookup,
    SetupChangeLog,
    SetupChangeRecord,
    SetupField,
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
    def changed(self) -> bool:
        return bool(self.container.changed_fields)

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Session-setup step requires stage {stage}")

    def load(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Session-setup requires input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        if state.revision != initial.expected_revision:
            raise PresenceRevisionConflictError()
        self.container.state = state
        self.container.stage = "loaded"
        return self

    async def validate_and_prepare(self, *, presets: PresetLookup) -> Self:
        self._require("loaded")
        initial, state = self.container.input, self.container.state
        if initial is None or state is None:
            raise RuntimeError("Session-setup validation requires loaded state")
        if list(initial.characters) != list(state.characters):
            raise ValueError("Active-session character IDs and order cannot be changed.")
        if initial.controlled_character_id not in initial.characters:
            raise ValueError("The controlled character must exist in this session.")
        if set(initial.character_preset_ids) - set(initial.characters):
            raise ValueError("A character source can only refer to a session character.")
        if len(set(initial.character_preset_ids.values())) != len(initial.character_preset_ids):
            raise ValueError("A character source can only be linked once in a session.")
        for preset_name in initial.character_preset_ids.values():
            if not await presets.exists(preset_name):
                # Divergence from Source: omit the preset name from error text.
                raise ValueError("Character source was not found.")
        admitted_presence = presence_admitting.run(
            PresenceInput(
                [str(item) for item in initial.scene.present_characters],
                tuple(initial.characters),
                initial.controlled_character_id,
            )
        )
        scene_draft = deepcopy(initial.scene)
        scene_draft.present_characters = admitted_presence
        fields: list[SetupField] = []
        if state.characters != initial.characters:
            fields.append("characters")
        if state.scene != scene_draft:
            fields.append("scene")
        if state.narrator_directives != initial.narrator_directives:
            fields.append("narrator_directives")
        if state.character_preset_ids != initial.character_preset_ids:
            fields.append("character_preset_ids")
        if state.control.controlled_character_id != initial.controlled_character_id:
            fields.append("controlled_character_id")
        if not fields:
            self.container.changed_fields = ()
            self.container.stage = "unchanged"
            return self
        candidate = deepcopy(state)
        candidate.characters = deepcopy(initial.characters)
        candidate.scene = scene_draft
        candidate.front_state = reconciling.run(
            FrontsInput(state.front_state, frozenset(str(item) for item in admitted_presence))
        )
        candidate.narrator_directives = initial.narrator_directives
        candidate.character_preset_ids = dict(initial.character_preset_ids)
        candidate.control = ControlOwnership(initial.controlled_character_id)
        candidate.revision += 1
        state_admitting.run(AdmitInput(candidate))
        self.container.changed_fields = tuple(fields)
        self.container.candidate = candidate
        self.container.stage = "prepared"
        return self

    def publish(self, *, store: FileStore) -> Self:
        self._require("prepared")
        candidate = self.container.candidate
        if candidate is None:
            raise RuntimeError("Session-setup publication requires a prepared candidate")
        publishing.run(PublishInput(candidate, None), store=store)
        self.container.stage = "published"
        return self

    def record_log(self, *, log: SetupChangeLog) -> Self:
        self._require("published")
        candidate, fields = self.container.candidate, self.container.changed_fields
        if candidate is None or not fields:
            raise RuntimeError("Session-setup logging requires a published edit")
        log.record(
            SetupChangeRecord(
                candidate.session_id,
                candidate.revision,
                fields,
                candidate.history.current_turn_number,
            )
        )
        return self

    async def present(
        self, *, output_filter: OutputFilter, new_operation_id: Callable[[], str]
    ) -> Self:
        if self.container.stage == "unchanged":
            target = self.container.state
            changed = False
        elif self.container.stage == "published":
            target = self.container.candidate
            changed = True
        else:
            raise RuntimeError("Session-setup presentation requires settled state")
        if target is None:
            raise RuntimeError("Session-setup presentation requires a target state")
        projected = projecting.run(ProjectionInput(target, target.control.controlled_character_id))
        presented = await presenting.run(
            projected,
            output_filter=output_filter,
            context=OutputContext(
                target, max(1, target.history.current_turn_number), new_operation_id()
            ),
        )
        self.container.output = Output(changed, presented)
        self.container.stage = "settled"
        return self

    def materialize(self) -> Output:
        self._require("settled")
        if self.container.output is None:
            raise RuntimeError("Session-setup has not finished")
        return self.container.output
