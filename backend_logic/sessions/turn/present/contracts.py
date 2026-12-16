from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.turn.execute.contracts import (
    AutomaticCompactionSummary,
    EffectiveInputView,
)
from backend_logic.sessions.turn.speakers.contracts import SpeakerResponse
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.resolution.contracts import StopReason


@dataclass(frozen=True, repr=False)
class CanonicalBeat:
    """One accepted resolution in canonical form (ref burst beat dict).

    Texts are canonical (names, private thought, whisper content); nothing here reaches
    the reader unless a viewer-visible history record of the same turn licenses it.
    """

    narration: str
    responses: tuple[SpeakerResponse, ...]
    next_speakers: tuple[ActorId | Literal["Narrator"], ...]
    turn_number: int


@dataclass(frozen=True, repr=False)
class Input:
    """Precondition: the caller holds the session lock and `state` is the state the
    turn left behind (published, or the untouched session when nothing was accepted).
    `effective_input` carries canonical submitted texts; it is projected as text."""

    state: SessionState
    beats: tuple[CanonicalBeat, ...]
    stop_reason: StopReason
    effective_input: EffectiveInputView | None
    automatic_compaction: AutomaticCompactionSummary
    transformed_fields: tuple[str, ...]
