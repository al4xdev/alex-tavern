from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.world.characters.contracts import ActorId

from ...state.contracts import SessionId, SessionState

type MoveField = Literal["speech", "thought", "action"]
type ForcedSpeaker = ActorId | Literal["Narrator"] | None


@dataclass(frozen=True, repr=False)
class InputTexts:
    speech: str
    thought: str
    action: str
    event: str

    def validate_transform(self, candidate: InputTexts) -> None:
        if not isinstance(candidate, InputTexts):
            raise TypeError("engine.input must return InputTexts")
        for before, after in zip(
            (self.speech, self.thought, self.action, self.event),
            (candidate.speech, candidate.thought, candidate.action, candidate.event),
            strict=True,
        ):
            if not isinstance(after, str):
                raise TypeError("Conversation texts must be strings")
            if bool(before.strip()) != bool(after.strip()):
                raise ValueError("Conversation transforms cannot populate or erase a field")


@dataclass(frozen=True, repr=False)
class Submission:
    texts: InputTexts
    force_speaker: str | None
    skip: bool
    audience: tuple[str, ...] | None
    responding_to: str | None


@dataclass(frozen=True, repr=False)
class CheckedSubmission:
    """Only empty/skip submission rules checked, NOT session admission or authority."""

    submission: Submission


@dataclass(frozen=True)
class Routing:
    requested_force_speaker: str | None
    skip: bool
    audience: tuple[ActorId, ...] | None


@dataclass(frozen=True, repr=False)
class InputContext:
    # Trusted in-process context, never a model payload or sandbox.
    state: SessionState
    turn_number: int
    operation_id: str
    routing: Routing


class InputFilter(Protocol):
    async def filter(self, initial: InputTexts, *, context: InputContext) -> InputTexts:
        """Adapter must validate EACH handler with fresh drafts, never disable on required failure.

        Routing is read-only metadata, not a return value. No implicit retry or narrative
        turn generation. Plugin model calls (e.g. translation) use adapter-bound SDK
        resources. Required failure journals sanitized metadata; cancellation propagates
        without that journal or disabling registration.
        """
        ...


@dataclass(frozen=True, repr=False)
class SubmittedObservation:
    session_id: SessionId
    turn_number: int
    texts: InputTexts
    requested_force_speaker: str | None
    skip: bool


@dataclass(frozen=True, repr=False)
class EffectiveObservation:
    session_id: SessionId
    turn_number: int
    texts: InputTexts
    requested_force_speaker: str | None
    skip: bool
    effective_force_speaker: ForcedSpeaker
    transformed_fields: tuple[MoveField, ...]


class InputObserver(Protocol):
    # Synchronous append effects; neither event adds audience/responding_to to source logs.
    def submitted(self, initial: SubmittedObservation) -> None: ...
    def effective(self, initial: EffectiveObservation) -> None: ...


@dataclass(frozen=True, repr=False)
class ResolvedInput:
    texts: InputTexts
    routing: Routing
    effective_force_speaker: ForcedSpeaker
    responding_to: str | None
    transformed_fields: tuple[MoveField, ...]
