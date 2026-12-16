from dataclasses import dataclass

from backend_logic.runtime.config.providers.contracts import TokenCount

from ..state.contracts import SessionId


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    output_tokens: TokenCount
