from dataclasses import dataclass, field

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.perspective import PersonView

from ...state.contracts import SessionState
from ..contracts import ObservedTag, ReaderActor, ReaderEvent


@dataclass(frozen=True)
class Input:
    state: SessionState = field(repr=False)
    viewer_id: ActorId


@dataclass(repr=False)
class Scope:
    # Only identity knowledge, not memories or private sheets, is needed by text projection.
    canonical_names: dict[ActorId, str]
    people: dict[ActorId, PersonView]
    labels: dict[ActorId, str]
    viewer: ReaderActor
    viewer_zone: str | None
    present: list[ActorId]


@dataclass
class EventProjection:
    events: list[ReaderEvent]
    tags: list[ObservedTag]
    visible_sources: dict[str, str]
