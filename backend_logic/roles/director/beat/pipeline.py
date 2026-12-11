from dataclasses import replace
from typing import Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.director.planning.decisions.describe import run as describe_decisions
from backend_logic.roles.director.planning.direction.describe import run as describe_direction
from backend_logic.roles.director.planning.direction.describe.contracts import (
    Input as DirectionInput,
)
from backend_logic.roles.director.prompts.system import run as rendering_system
from backend_logic.roles.director.prompts.system.contracts import Input as SystemInput
from backend_logic.roles.director.prompts.user.history import run as rendering_history
from backend_logic.roles.director.prompts.user.history.contracts import Input as HistoryInput
from backend_logic.roles.director.prompts.user.prefix import run as rendering_prefix
from backend_logic.roles.director.prompts.user.prefix.contracts import Input as PrefixInput
from backend_logic.roles.director.prompts.user.prepare import run as preparing_user
from backend_logic.roles.director.prompts.user.prepare.contracts import Input as PrepareInput
from backend_logic.roles.director.prompts.user.scene import run as rendering_scene
from backend_logic.roles.director.prompts.user.scene.contracts import Input as SceneInput
from backend_logic.roles.director.prompts.user.tail import run as rendering_tail
from backend_logic.roles.director.prompts.user.tail.contracts import Input as TailInput
from backend_logic.roles.director.references.forced import run as resolving_forced
from backend_logic.roles.director.references.forced.contracts import Input as ForcedInput
from backend_logic.runtime.model.contracts import Input as ModelInput

from .container import Container, Stage
from .context import run as director_context
from .context.contracts import Input as ContextInput
from .contracts import AGENT, HINT_CORRECTION, DirectorBeatProposal, Input, ModelCall
from .decode import run as decoding
from .decode.contracts import Input as DecodeInput
from .schema import run as building_schema
from .schema.contracts import Input as SchemaInput
from .validation import validate_canonical_proposal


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
            raise RuntimeError(f"Director-beat step requires stage {stage}")

    def prepare_prompt(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Director beat requires input")
        direction_lines = (
            describe_direction.run(
                DirectionInput(
                    initial.direction,
                    initial.front_state,
                    initial.characters,
                    initial.front_id,
                )
            )
            if initial.direction is not None or initial.front_id is not None
            else None
        )
        decision_lines = describe_decisions.run(initial.decision_context)
        prepared = preparing_user.run(
            PrepareInput(
                initial.characters,
                initial.scene,
                initial.history,
                initial.physical_context,
                initial.local_context,
                initial.story_summary,
                direction_lines,
                decision_lines,
            )
        )
        references = prepared.references
        context_lines = director_context.run(
            ContextInput(initial.characters, initial.scene, references, prepared.extra_context)
        )
        forced = resolving_forced.run(ForcedInput(references, initial.forced_speaker))
        present_public = tuple(references.public(cid) for cid in references.present)
        system_prompt = rendering_system.run(
            SystemInput(present_public, initial.narrator_directives)
        )
        prefix_prompt = rendering_prefix.run(
            PrefixInput(
                initial.characters,
                initial.scene,
                references,
                None if initial.local_context is None else initial.local_context.actors,
                prepared.story_summary,
            )
        )
        history_prompt = rendering_history.run(
            HistoryInput(prefix_prompt, references, prepared.history, prepared.event_lines)
        )
        scene_prompt = rendering_scene.run(
            SceneInput(
                history_prompt,
                initial.characters,
                initial.scene,
                references,
                initial.physical_context,
                None if initial.local_context is None else initial.local_context.actors,
            )
        )
        user_prompt = rendering_tail.run(
            TailInput(
                scene_prompt,
                prepared.direction_lines,
                initial.narrator_hint,
                context_lines,
                forced,
            )
        )

        pressure_requested = bool(
            initial.narrator_hint.strip() and not initial.hint_is_control_signal
        )
        raw_schema = building_schema.run(
            SchemaInput(
                present_public,
                forced.public_reference,
                initial.physical_context,
                pressure_requested,
            )
        )
        self.container.references = references
        self.container.forced_public = forced.public_reference
        self.container.schema_def = raw_schema
        self.container.request = ModelInput(
            Fresh(
                (Message("system", system_prompt), Message("user", user_prompt.text)),
                JsonSchema(SchemaName("narrator_turn"), decode_schema(raw_schema)),
                initial.output_tokens,
            ),
            Observation(initial.session_id, initial.turn_number, AGENT, "", None),
            2,
        )
        self.container.stage = "prepared"
        return self

    async def call_model(self, *, call: ModelCall) -> Self:
        self._require("prepared")
        initial, request = self.container.input, self.container.request
        if initial is None or request is None:
            raise RuntimeError("Director beat call requires prepared request")
        output = await call(request)
        pressure_requested = bool(
            initial.narrator_hint.strip() and not initial.hint_is_control_signal
        )
        admitted = output.exchange.admitted
        if isinstance(admitted, (ObjectOutput, ValueOutput)) and isinstance(admitted.value, dict):
            raw_idx = admitted.value.get("manifested_event_index")
            if pressure_requested and raw_idx is None:
                retry_request = replace(
                    request,
                    request=replace(
                        request.request,
                        messages=(*request.request.messages, Message("user", HINT_CORRECTION)),
                    ),
                    observation=replace(request.observation, guard_retry="hint_omitted"),
                )
                output = await call(retry_request)
        self.container.output = output
        self.container.stage = "called"
        return self

    def decode_and_admit(self) -> Self:
        self._require("called")
        initial, references, output = (
            self.container.input,
            self.container.references,
            self.container.output,
        )
        if initial is None or references is None or output is None:
            raise RuntimeError("Director beat admission requires model output")
        admitted = output.exchange.admitted
        if not isinstance(admitted, (ObjectOutput, ValueOutput)) or not isinstance(
            admitted.value, dict
        ):
            raise ValueError("Director response must be a JSON object")
        proposal = decoding.run(
            DecodeInput(
                admitted.value,
                references,
                initial.forced_speaker,
                initial.characters,
                initial.scene,
                initial.history,
            )
        )
        pressure_requested = bool(
            initial.narrator_hint.strip() and not initial.hint_is_control_signal
        )
        validate_canonical_proposal(
            proposal,
            initial.characters,
            initial.scene,
            initial.physical_context,
            pressure_requested=pressure_requested,
        )
        self.container.proposal = proposal
        self.container.stage = "admitted"
        return self

    def materialize(self) -> DirectorBeatProposal:
        self._require("admitted")
        if self.container.proposal is None:
            raise RuntimeError("Director beat has not completed admission")
        return self.container.proposal
