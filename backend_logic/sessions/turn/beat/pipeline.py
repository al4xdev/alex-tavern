from typing import Self

from backend_logic.roles.director.beat import run as calling_director
from backend_logic.roles.director.beat.contracts import DirectorBeatProposal, ModelCall
from backend_logic.roles.director.beat.contracts import Input as BeatInput
from backend_logic.roles.director.beat.validation import validate_canonical_proposal
from backend_logic.roles.director.local.capture import run as capturing_local
from backend_logic.roles.director.local.capture.contracts import Input as LocalCaptureInput

from .container import Container, Stage
from .contracts import Input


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

    def capture_local(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Turn beat requires input")
        state = initial.state
        self.container.local = capturing_local.run(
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
        self.container.stage = "captured"
        return self

    async def call_director(self, *, call: ModelCall) -> Self:
        self._require("captured")
        # The capture is None when the beat has no front; the stage proves it ran.
        initial, local = self.container.input, self.container.local
        if initial is None:
            raise RuntimeError("Turn beat Director call requires input")
        state = initial.state
        self.container.proposal = await calling_director.run(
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
                front_id=initial.front_id,
            ),
            call=call,
        )
        self.container.stage = "called"
        return self

    def admit(self) -> Self:
        """Canonical validation of whatever `roles.director.beat` returned.

        The role validates its own decoding; this repeats it against the session state at
        the turn level, so a proposal changed by a wrapper of that run (the former
        `narrator.call`/`narrator.output`) still cannot name an absent actor or a missing
        event occurrence.
        """
        self._require("called")
        initial, proposal = self.container.input, self.container.proposal
        if initial is None or proposal is None:
            raise RuntimeError("Turn beat admission requires the Director proposal")
        validate_canonical_proposal(
            proposal,
            initial.state.characters,
            initial.state.scene,
            initial.physical_context,
            pressure_requested=bool(initial.hint.strip() and not initial.hint_is_control),
        )
        self.container.stage = "admitted"
        return self

    def materialize(self) -> DirectorBeatProposal:
        self._require("admitted")
        if self.container.proposal is None:
            raise RuntimeError("Turn beat has not completed validation")
        return self.container.proposal
