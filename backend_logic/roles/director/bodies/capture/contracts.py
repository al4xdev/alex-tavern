from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    characters: dict[ActorId, Character]
    scene: Scene


@dataclass(frozen=True, repr=False)
class CapturedBody:
    """Present body snapshot for the Director, not a character mind or model payload."""

    actor_id: ActorId
    actor_name: str
    outfit: str
    physical_description: str
