from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.world.characters.contracts import ActorId

from ...state.contracts import SessionId


class Clock(Protocol):
    def __call__(self) -> str: ...


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    present_characters: list[str]
    expected_revision: int


@dataclass(frozen=True)
class PresenceChangeRecord:
    """Source `log_presence_change` fields."""

    session_id: SessionId
    origin: Literal["human"]
    changed_ids: list[ActorId]
    revision: int
    edit_id: str
    turn_number: int


class PresenceChangeLog(Protocol):
    def record(self, entry: PresenceChangeRecord) -> None: ...


@dataclass(frozen=True, repr=False)
class Output:
    changed: Literal[True]
    present_characters: list[ActorId | Literal["Player"]]
    revision: int
    edit_id: str
