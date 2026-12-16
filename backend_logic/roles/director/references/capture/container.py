from dataclasses import dataclass, field

from backend_logic.world.characters.contracts import ActorId

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    by_name: dict[str, ActorId] = field(default_factory=dict)
    by_id: dict[ActorId, str] = field(default_factory=dict)
    present: tuple[ActorId, ...] = ()
    names_checked: bool = False
    presence_selected: bool = False
    scene_checked: bool = False
