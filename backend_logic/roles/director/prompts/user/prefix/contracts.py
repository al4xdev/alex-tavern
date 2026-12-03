"""Partial Director text only; the caller owns admission and the session lock."""

from dataclasses import dataclass

from backend_logic.roles.director.local.capture.contracts import CapturedActor
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    """Same admitted world/references/capture as preparation, without intervening mutation.

    None selects global scope; an empty actor tuple still selects local scope.
    No current ownership, draft, history or forced-routing authority is required.
    """

    characters: dict[ActorId, Character]
    scene: Scene
    references: References
    local_actors: tuple[CapturedActor, ...] | None
    story_summary: str


@dataclass(frozen=True, repr=False)
class UserPrefix:
    """Owned new list through summary, before HISTORY; not complete model messages.

    The wrapper is frozen, not its list. Later rendering may continue this list.
    """

    lines: list[str]
