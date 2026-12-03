from dataclasses import dataclass, field

from ..contracts import FrontState, NarrativeFront
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    revisions_checked: bool = False
    graphs_checked: bool = False
    accepted: FrontState | None = None
    current_fronts: dict[str, NarrativeFront] = field(default_factory=dict)
    accepted_fronts: dict[str, NarrativeFront] = field(default_factory=dict)
    # event_id -> fronts that may newly list it after a beat ownership transfer
    transferred_effects: dict[str, set[str]] = field(default_factory=dict)
    fronts_checked: bool = False
    beats_checked: bool = False
    events_checked: bool = False
    decisions_checked: bool = False
