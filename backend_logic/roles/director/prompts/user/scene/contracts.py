"""Partial Director text through CURRENT SCENE, physical authority, and CURRENT MOODS."""

from dataclasses import dataclass

from backend_logic.roles.director.local.capture.contracts import CapturedActor
from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.roles.director.prompts.user.history.contracts import UserHistory
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    """Continues the owned history list with admitted world, references, physical, and actors.

    None for local_actors selects global mood scope (present cast); a tuple selects local scope.
    No human control ownership or routing authority enters this contract.
    """

    history: UserHistory
    characters: dict[ActorId, Character]
    scene: Scene
    references: References
    physical: PhysicalContext | None
    local_actors: tuple[CapturedActor, ...] | None


@dataclass(frozen=True, repr=False)
class UserScene:
    """Same owned list as history.lines extended through CURRENT MOODS.

    The wrapper is frozen, not its list. Later rendering continues this list.
    """

    lines: list[str]
