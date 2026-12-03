from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.roles.character.act.contracts import (
    CharacterOutput,
    ModelCall,
    WhisperGuardSink,
)
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.perception.scope.contracts import ScopedEvent

type SpeechDropReason = Literal[
    "agency",
    "echo",
    "internal_id",
    "foreign_language",
    "whisper_leak",
    "voiced_by_owner",
    "mandate_ignored",
    "routing_failed",
    "routed_intent_missing",
]


class PreparePerspective(Protocol):
    async def __call__(self, viewer_id: ActorId, step: int, /) -> None:
        """Ensure/update one speaker's perspective ledger before their prompt."""
        ...


class AlignmentImpulseLookup(Protocol):
    async def __call__(self, state: SessionState, character_id: ActorId, step: int, /) -> str:
        """Optional transient dramatic alignment impulse for one character call."""
        ...


class CharacterCallHook(Protocol):
    async def __call__(
        self,
        inner: Callable[[], Awaitable[CharacterOutput]],
        state: SessionState,
        character_id: ActorId,
        turn_number: int,
        /,
    ) -> CharacterOutput: ...


class CharacterOutputHook(Protocol):
    async def __call__(
        self,
        output: CharacterOutput,
        state: SessionState,
        character_id: ActorId,
        turn_number: int,
        /,
    ) -> CharacterOutput: ...


class SpeechDropSink(Protocol):
    def __call__(
        self,
        session_id: SessionId,
        turn_number: int,
        subject_id: ActorId,
        reason: SpeechDropReason,
        detail: str,
        /,
    ) -> None:
        """Record audible_speech_drop observation without coupling to disk."""
        ...


@dataclass(frozen=True, repr=False)
class SpeechIntent:
    event: ScopedEvent
    spoken: str
    heard_by: tuple[ActorId, ...] | None


@dataclass(frozen=True, repr=False)
class SpeakerResponse:
    character_id: ActorId
    speech: str | None
    thought: str | None
    action_intent: str | None


@dataclass(frozen=True, repr=False)
class Input:
    """Turn speaker-queue and speech-intent resolution input.

    Precondition: ``state.history.inputs`` is non-empty and its last InputRecord
    has ``turn_number == step`` so sequential replies are appended to the active
    turn's records immediately before the next speaker runs.
    """

    state: SessionState
    queue: tuple[ActorId | Literal["Narrator"], ...]
    events: tuple[ScopedEvent, ...]
    step: int
    turn_audience: tuple[ActorId, ...] | None
    output_tokens: TokenCount
    context_max: TokenCount | None = None
    max_sentences: int = 3
    language: str = ""


@dataclass(frozen=True, repr=False)
class Output:
    callable_speakers: tuple[ActorId, ...]
    pruned_events: tuple[ScopedEvent, ...]
    admissible_intents: tuple[SpeechIntent, ...]
    responses: list[SpeakerResponse]
    records: list[HistoryRecord]


__all__ = [
    "AlignmentImpulseLookup",
    "CharacterCallHook",
    "CharacterOutput",
    "CharacterOutputHook",
    "Input",
    "ModelCall",
    "Output",
    "PreparePerspective",
    "SpeakerResponse",
    "SpeechDropReason",
    "SpeechDropSink",
    "SpeechIntent",
    "WhisperGuardSink",
]
