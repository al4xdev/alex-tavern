from dataclasses import dataclass, field

from backend_logic.world.fronts.contracts import FrontBeat, NarrativeFront

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    selected: NarrativeFront | None = None
    beat: FrontBeat | None = None
    lines: list[str] = field(default_factory=list)
    global_described: bool = False
    front_described: bool = False
    beat_described: bool = False
