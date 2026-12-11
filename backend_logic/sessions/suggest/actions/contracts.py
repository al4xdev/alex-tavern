from dataclasses import dataclass

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionId


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    output_tokens: TokenCount
    context_max: TokenCount | None = None
    max_sentences: int = 3
