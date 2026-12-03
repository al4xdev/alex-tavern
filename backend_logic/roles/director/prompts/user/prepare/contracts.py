"""Private preparation, not a model payload or a full user prompt.

Global history retains the caller's alias and all record kinds. Local history
retains the narrower captured record type; its new list is only a shallow copy.
Neither branch exposes current control ownership or promises deep immutability.
"""

from dataclasses import dataclass

from backend_logic.roles.director.local.capture.contracts import CapturedHistoryRow, LocalContext
from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.state.history import InputHistory
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    """Caller owns admitted world/history under its lock; references are rechecked here."""

    characters: dict[ActorId, Character]
    scene: Scene
    history: InputHistory
    physical: PhysicalContext | None
    local: LocalContext | None
    story_summary: str
    direction_lines: tuple[str, ...] | None
    extra_context: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class GlobalHistory:
    inputs: InputHistory


@dataclass(frozen=True, repr=False)
class LocalHistory:
    rows: list[CapturedHistoryRow]


type PreparedHistory = GlobalHistory | LocalHistory


@dataclass(frozen=True, repr=False)
class PreparedContext:
    references: References
    history: PreparedHistory
    event_lines: tuple[str, ...]
    story_summary: str
    direction_lines: tuple[str, ...] | None
    extra_context: tuple[str, ...]
