from dataclasses import dataclass
from typing import Protocol

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.presentation.contracts import MoveSuggestion
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.world.characters.contracts import ActorId


class SuggestionsOutputHook(Protocol):
    async def __call__(
        self,
        suggestions: list[MoveSuggestion],
        state: SessionState,
        target_id: ActorId,
        /,
    ) -> list[MoveSuggestion]: ...


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    output_tokens: TokenCount
    context_max: TokenCount | None = None
    max_sentences: int = 3
