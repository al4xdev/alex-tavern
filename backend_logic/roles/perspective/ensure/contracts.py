from dataclasses import dataclass

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.perspective import Perspective

# Ref agents/perspective.py:444-445: revise at 20 raw lines, keep the newest 8 raw.
MEMORY_REVISION_TRIGGER = 20
MEMORY_KEEP_RAW_TAIL = 8
FALLBACK_REFERENCE = "an unfamiliar person"


@dataclass(frozen=True, repr=False)
class Input:
    """`character_max_tokens`/`summarizer_max_tokens` are the active provider's config values.

    Identity calls use max(4096, character_max_tokens) and memory revision uses
    summarizer_max_tokens (ref agents/perspective.py:249,350,530); no role default.
    """

    state: SessionState
    viewer_id: ActorId
    turn_number: int
    character_max_tokens: TokenCount
    summarizer_max_tokens: TokenCount


@dataclass(frozen=True, repr=False)
class Output:
    perspective: Perspective
    initialized: bool
    identity_updated: bool
    memory_revised: bool
