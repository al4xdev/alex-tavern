from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.runtime.config.providers.contracts import TokenCount, WordCount
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.perception.scope.contracts import ScopedEvent


class PreparePerspective(Protocol):
    async def __call__(self, viewer_id: ActorId, step: int, /) -> None:
        """Prepare/update one speaker's perspective ledger concurrently with prose."""
        ...


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    events: tuple[ScopedEvent, ...]
    queue: tuple[ActorId | Literal["Narrator"], ...]
    step: int
    multi_beat: bool
    output_tokens: TokenCount
    context_max: TokenCount | None = None
    min_words: WordCount = WordCount(150)
    blocking: dict[ActorId, str] | None = None


@dataclass(frozen=True, repr=False)
class Output:
    player_narration: str
    records: list[HistoryRecord]
    clusters: tuple[frozenset[ActorId] | None, ...]
