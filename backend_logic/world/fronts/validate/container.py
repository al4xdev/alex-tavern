from dataclasses import dataclass, field

from backend_logic.world.characters.contracts import ActorId

from ..contracts import FrontBeat, FrontEvent, NarrativeFront, PendingDecision
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    shape_checked: bool = False
    counters_checked: bool = False
    identities_checked: bool = False
    dependencies_checked: bool = False
    decisions_checked: bool = False
    events_checked: bool = False
    fronts_checked: bool = False
    successors_checked: bool = False
    decisions: dict[str, PendingDecision] = field(default_factory=dict)
    events: dict[str, FrontEvent] = field(default_factory=dict)
    fronts: dict[str, NarrativeFront] = field(default_factory=dict)
    event_ids: set[str] = field(default_factory=set)
    front_ids: set[str] = field(default_factory=set)
    known_dependencies: set[str] = field(default_factory=set)
    dependency_incoming: dict[str, int] = field(default_factory=dict)
    dependents: dict[str, list[str]] = field(default_factory=dict)
    dependency_ready: list[str] = field(default_factory=list)
    dependencies_visited: int = 0
    transition_ids: set[str] = field(default_factory=set)
    assignments: set[ActorId] = field(default_factory=set)
    beat_ids: list[str] = field(default_factory=list)
    pending_beats: list[FrontBeat] = field(default_factory=list)
    successors: dict[str, list[str]] = field(default_factory=dict)
    successor_incoming: dict[str, int] = field(default_factory=dict)
    successor_ready: list[str] = field(default_factory=list)
    successors_visited: int = 0
