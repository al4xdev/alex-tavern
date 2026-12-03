from copy import deepcopy
from dataclasses import replace as dc_replace
from typing import Self

from backend_logic.roles.director.beat import run as calling_director
from backend_logic.roles.director.beat.contracts import DirectorBeatProposal, ModelCall
from backend_logic.roles.director.beat.contracts import Input as BeatInput
from backend_logic.roles.director.beat.schema import validate_canonical_proposal
from backend_logic.roles.director.local.capture import run as capturing_local
from backend_logic.roles.director.local.capture.contracts import Input as LocalCaptureInput
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.extensions import PluginDocuments

from .container import Container, Stage
from .contracts import (
    Input,
    NarratorCallHook,
    NarratorContextHook,
    NarratorOutputHook,
    NarratorSchemaHook,
    SchemaExtension,
)

_CORE_DIRECTOR_KEYS = frozenset(
    {
        "scene_blocking",
        "next_speakers",
        "perception_events",
        "scene_update",
        "mood_updates",
        "physical_proposal",
        "zone_moves",
        "zone_link_updates",
        "decision_requests",
        "decision_responses",
        "time_skip_ticks",
        "time_skip_summary",
        "manifested_event_index",
        "blocking",
        "return_control",
    }
)


def _snapshot_state(state: SessionState) -> SessionState:
    copied = deepcopy(state)
    copied.plugin_state = PluginDocuments({})
    return copied


def _check_unmutated(state: SessionState, snapshot: SessionState) -> None:
    current = dc_replace(state, plugin_state=PluginDocuments({}))
    if current != snapshot:
        raise ValueError("Director source operation mutated canonical input state")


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
            raise RuntimeError(f"Turn-beat step requires stage {stage}")

    async def collect_context(self, *, on_context: NarratorContextHook | None) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Turn beat requires input")
        snapshot = _snapshot_state(initial.state)
        lines: list[str] = []
        if on_context is not None:
            lines = await on_context(lines, initial.state, initial.step)
        _check_unmutated(initial.state, snapshot)
        self.container.snapshot = snapshot
        self.container.extra_context = list(lines)
        self.container.stage = "context"
        return self

    async def collect_schema(self, *, on_schema: NarratorSchemaHook | None) -> Self:
        self._require("context")
        initial, snapshot = self.container.input, self.container.snapshot
        if initial is None or snapshot is None:
            raise RuntimeError("Turn beat schema collection requires context stage")
        extension = SchemaExtension()
        if on_schema is not None:
            extension = await on_schema(extension, initial.state, initial.step)
        _check_unmutated(initial.state, snapshot)
        if _CORE_DIRECTOR_KEYS & extension.properties.keys():
            raise ValueError("Plugin schema cannot shadow core Director fields")
        self.container.extension = extension
        self.container.stage = "schema"
        return self

    async def call_director(self, *, call: ModelCall, on_call: NarratorCallHook | None) -> Self:
        self._require("schema")
        initial, snapshot, extra_context, extension = (
            self.container.input,
            self.container.snapshot,
            self.container.extra_context,
            self.container.extension,
        )
        if initial is None or snapshot is None or extra_context is None or extension is None:
            raise RuntimeError("Turn beat director call requires prepared schema")

        async def default_call() -> DirectorBeatProposal:
            state = initial.state
            local = capturing_local.run(
                LocalCaptureInput(
                    state.revision,
                    state.characters,
                    state.scene,
                    state.front_state,
                    state.history,
                    state.direction,
                    initial.front_id,
                    initial.selected_event_ids,
                    state.story_summary,
                )
            )
            return await calling_director.run(
                BeatInput(
                    session_id=state.session_id,
                    turn_number=initial.step,
                    characters=state.characters,
                    scene=state.scene,
                    history=state.history,
                    story_summary=state.story_summary,
                    narrator_directives=state.narrator_directives,
                    forced_speaker=initial.forced_speaker,
                    narrator_hint=initial.hint,
                    hint_is_control_signal=initial.hint_is_control,
                    output_tokens=initial.output_tokens,
                    physical_context=initial.physical_context,
                    decision_context=initial.decision_context,
                    local_context=local,
                    direction=state.direction,
                    front_state=state.front_state,
                    extra_context=tuple(extra_context),
                    extra_schema_properties=dict(extension.properties),
                    extra_schema_required=tuple(extension.required),
                    front_id=initial.front_id,
                ),
                call=call,
            )

        if on_call is not None:
            proposal = await on_call(default_call, initial.state, initial.step)
        else:
            proposal = await default_call()
        _check_unmutated(initial.state, snapshot)
        self.container.proposal = proposal
        self.container.stage = "called"
        return self

    async def filter_and_validate_output(self, *, on_output: NarratorOutputHook | None) -> Self:
        self._require("called")
        initial, snapshot, proposal = (
            self.container.input,
            self.container.snapshot,
            self.container.proposal,
        )
        if initial is None or snapshot is None or proposal is None:
            raise RuntimeError("Turn beat output validation requires proposal")
        if on_output is not None:
            proposal = await on_output(proposal, initial.state, initial.step)
        _check_unmutated(initial.state, snapshot)
        pressure_requested = bool(initial.hint.strip() and not initial.hint_is_control)
        validate_canonical_proposal(
            proposal,
            initial.state.characters,
            initial.state.scene,
            initial.physical_context,
            pressure_requested=pressure_requested,
        )
        self.container.proposal = proposal
        self.container.stage = "admitted"
        return self

    def materialize(self) -> DirectorBeatProposal:
        self._require("admitted")
        if self.container.proposal is None:
            raise RuntimeError("Turn beat has not completed validation")
        return self.container.proposal
