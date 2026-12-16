from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.world.characters.contracts import ActorId

from .contracts import Input, Output

type Stage = Literal["empty", "clustered", "rendered"]


@dataclass(frozen=True)
class RenderTarget:
    viewers: frozenset[ActorId] | None
    staging_viewers: frozenset[ActorId] | None


@dataclass(repr=False)
class Container:
    input: Input | None = None
    targets: tuple[RenderTarget, ...] | None = None
    prepare_ids: tuple[ActorId, ...] | None = None
    records: list[HistoryRecord] | None = None
    player_narration: str | None = None
    output: Output | None = None
    stage: Stage = "empty"
