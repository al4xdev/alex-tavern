from dataclasses import dataclass

from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    """Default Director model's FOREIGN perception_events field, public names not IDs.

    Snapshot names/scene belong to the same occurrence epoch used to construct its
    request. This is not the trusted canonical hook-return boundary, full Director
    response admission, remapping of other proposal fields, or physical confirmation.
    """

    raw_events: JsonValue
    canonical_names: dict[ActorId, str]
    scene: Scene
