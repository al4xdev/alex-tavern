from typing import Self

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.world.characters.contracts import ActorId

from ..contracts import (
    EffectiveObservation,
    ForcedSpeaker,
    InputObserver,
    MoveField,
    ResolvedInput,
    Routing,
    SubmittedObservation,
)
from ..transform import run as transforming
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def confirm_response(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Input resolution requires state and checked submission")
        initial = self.container.input
        response = initial.checked.submission.responding_to
        decision = next(
            (item for item in initial.state.front_state.decisions if item.decision_id == response),
            None,
        )
        if response is not None and (
            initial.checked.submission.skip
            or decision is None
            or decision.status != "pending"
            or decision.actor_id != initial.state.control.controlled_character_id
        ):
            raise ValueError(
                "Response must link a pending decision addressed to the submitting actor"
            )
        self.container.response_confirmed = True
        return self

    def prepare_routing(self) -> Self:
        if self.container.input is None or not self.container.response_confirmed:
            raise RuntimeError("Routing requires confirmed response link")
        submission = self.container.input.checked.submission
        audience = submission.audience
        if audience is not None:
            if not submission.texts.speech.strip() and not submission.texts.action.strip():
                raise ValueError("audience (whisper) requires speech or action")
            if not audience:
                raise ValueError("audience cannot be an empty list")
            unknown = [
                actor for actor in audience if actor not in self.container.input.state.characters
            ]
            if unknown:
                raise ValueError(f"audience references unknown character IDs: {unknown}")
            absent = [
                actor
                for actor in audience
                if actor not in self.container.input.state.scene.present_characters
            ]
            if absent:
                raise ValueError(f"audience references absent characters: {absent}")
        self.container.routing = Routing(
            submission.force_speaker,
            submission.skip,
            None
            if audience is None
            else tuple({actor: ActorId(actor) for actor in audience}.values()),
        )
        return self

    def observe_submitted(self, *, observer: InputObserver) -> Self:
        if self.container.input is None or self.container.routing is None:
            raise RuntimeError("Raw observation requires session-validated routing")
        observer.submitted(
            SubmittedObservation(
                self.container.input.state.session_id,
                self.container.input.turn_number,
                self.container.input.checked.submission.texts,
                self.container.routing.requested_force_speaker,
                self.container.routing.skip,
            )
        )
        self.container.submitted_observed = True
        return self

    async def transform(self) -> Self:
        if (
            self.container.input is None
            or self.container.routing is None
            or not self.container.submitted_observed
        ):
            raise RuntimeError("Input transform requires raw observation and routing")
        submitted = self.container.input.checked.submission.texts
        try:
            transformed = await transforming.run(submitted)
            # Routing, audience and records were decided from the submitted texts, so a
            # transform may reword a field but never populate or erase one.
            pairs = (
                (submitted.speech, transformed.speech),
                (submitted.thought, transformed.thought),
                (submitted.action, transformed.action),
                (submitted.event, transformed.event),
            )
            if any(bool(before.strip()) != bool(after.strip()) for before, after in pairs):
                raise ValueError("Input transform cannot populate or erase a field")
        except Exception as error:
            raise BoundaryError("input", "turn", operation_id=None, committed=False) from error
        self.container.transformed = transformed
        return self

    def resolve_force_and_changes(self) -> Self:
        if (
            self.container.input is None
            or self.container.routing is None
            or self.container.transformed is None
        ):
            raise RuntimeError("Effective input requires the transformed texts")
        requested = self.container.routing.requested_force_speaker
        effective: ForcedSpeaker = None
        if requested == "Narrator":
            effective = "Narrator"
        elif (
            requested
            and requested in self.container.input.state.characters
            and requested in self.container.input.state.scene.present_characters
        ):
            effective = ActorId(requested)
        original = self.container.input.checked.submission.texts
        comparisons: tuple[tuple[MoveField, str, str], ...] = (
            ("speech", original.speech, self.container.transformed.speech),
            ("thought", original.thought, self.container.transformed.thought),
            ("action", original.action, self.container.transformed.action),
        )
        self.container.output = ResolvedInput(
            self.container.transformed,
            self.container.routing,
            effective,
            self.container.input.checked.submission.responding_to,
            tuple(name for name, before, after in comparisons if before != after),
        )
        return self

    def observe_effective(self, *, observer: InputObserver) -> Self:
        if self.container.input is None or self.container.output is None:
            raise RuntimeError("Effective observation requires resolved input")
        observer.effective(
            EffectiveObservation(
                self.container.input.state.session_id,
                self.container.input.turn_number,
                self.container.output.texts,
                self.container.output.routing.requested_force_speaker,
                self.container.output.routing.skip,
                self.container.output.effective_force_speaker,
                self.container.output.transformed_fields,
            )
        )
        self.container.effective_observed = True
        return self

    def materialize(self) -> ResolvedInput:
        if self.container.output is None or not self.container.effective_observed:
            raise RuntimeError("Resolved input requires completed effective observation")
        return self.container.output
