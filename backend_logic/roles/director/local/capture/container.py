from dataclasses import dataclass, field

from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.state.history import InputRecord, UndoSnapshot
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import FrontEvent, NarrativeFront

from .contracts import CapturedActor, CapturedHistoryRow, CapturedRecord, Input


@dataclass(frozen=True, repr=False)
class Selection:
    source: InputRecord
    records: tuple[CapturedRecord, ...]


@dataclass
class Container:
    input: Input | None = None
    owner: NarrativeFront | None = None
    owner_selected: bool = False
    references: References | None = None
    history_checked: bool = False
    participants: frozenset[ActorId] = frozenset()
    actors: tuple[CapturedActor, ...] | None = None
    record_buffer: list[CapturedRecord] = field(default_factory=list)
    selections: list[Selection] = field(default_factory=list)
    history_selected: bool = False
    events: dict[str, FrontEvent] = field(default_factory=dict)
    selected_ids: set[str] = field(default_factory=set)
    events_checked: bool = False
    event_lines: list[str] = field(default_factory=list)
    selected_indexes: set[int] = field(default_factory=set)
    events_captured: bool = False
    current_snapshot: UndoSnapshot | None = None
    history: list[CapturedHistoryRow] = field(default_factory=list)
    history_detached: bool = False
    planning_lines: tuple[str, ...] | None = None
