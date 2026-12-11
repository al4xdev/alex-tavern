from dataclasses import dataclass

from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    """The admitted world this beat's prompt was prepared from, plus its decision lines.

    `characters`/`scene` are keyed by internal ids; a line must name actors through
    `references.public` (exact mind names), never an id, and must not single out the
    controlled character, which this contract deliberately does not expose.
    """

    characters: dict[ActorId, Character]
    scene: Scene
    references: References
    decision_lines: tuple[str, ...]
