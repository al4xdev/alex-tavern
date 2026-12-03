from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.presentation.contracts import MoveSuggestion, SuggestionsPayload
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId

from .contracts import Input

type Stage = Literal["empty", "loaded", "suggested", "filtered", "presented"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    target_id: ActorId | None = None
    suggestions: list[MoveSuggestion] | None = None
    output: SuggestionsPayload | None = None
    stage: Stage = "empty"
