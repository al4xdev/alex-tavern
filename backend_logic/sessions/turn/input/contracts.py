from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.world.characters.contracts import ActorId

from ...state.contracts import SessionId

type MoveField = Literal["speech", "thought", "action"]
type ForcedSpeaker = ActorId | Literal["Narrator"] | None


@dataclass(frozen=True, repr=False)
class InputTexts:
    speech: str
    thought: str
    action: str
    event: str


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
