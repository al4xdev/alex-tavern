from dataclasses import dataclass
from typing import Protocol

from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.perception.scope.contracts import ScopedEvent


@dataclass(frozen=True)
class ZoneLinkDroppedEvent:
    session_id: SessionId
    turn_number: int
    zone: str
    dropped: tuple[str, ...]


@dataclass(frozen=True)
class SiblingZonesLinkedEvent:
    session_id: SessionId
    zone: str
    other: str
    prefix: str


@dataclass(frozen=True)
class TimeSkipEvent:
    session_id: SessionId
    turn_number: int
    ticks: int
    summary: str
    narrative_tick_after: int


type CanonLogEvent = ZoneLinkDroppedEvent | SiblingZonesLinkedEvent | TimeSkipEvent


class CanonLog(Protocol):
    def record(self, event: CanonLogEvent) -> None: ...


@dataclass(frozen=True, repr=False)
class ApplyCanon:
    state: SessionState
    scene_update: dict[str, str | None] | None
    zone_moves: dict[ActorId, str]
    zone_link_updates: dict[str, list[str]]
    step: int


@dataclass(frozen=True, repr=False)
class ApplyTimeSkip:
    state: SessionState
    ticks: int
    summary: str
    step: int
    next_event_index: int


@dataclass(frozen=True, repr=False)
class UpdateScene:
    state: SessionState
    scene_update: dict[str, str | None] | None


@dataclass(frozen=True, repr=False)
class UpdateMoods:
    state: SessionState
    mood_updates: dict[ActorId, str]


type Input = ApplyCanon | ApplyTimeSkip | UpdateScene | UpdateMoods


@dataclass(frozen=True, repr=False)
class Output:
    state: SessionState
    scene_update: dict[str, str | None] | None = None
    appended_event: ScopedEvent | None = None
