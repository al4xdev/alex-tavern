from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    """Private program data; no ownership, mutation, history or model payload here."""

    characters: dict[ActorId, Character]
    scene: Scene


@dataclass(frozen=True, repr=False)
class References:
    """Detached exact mind names, including absent actors; cast-ordered presence.

    Internal IDs remain private. Unlike Source's mutable lookup maps, the public
    result uses tuples; consumers must not infer control ownership from presence.
    Construction alone is not admission: capture.run owns name/scene checks.
    """

    actors: tuple[tuple[ActorId, str], ...]
    present: tuple[ActorId, ...]

    def public(self, identity: str) -> str:
        """Resolve exact identity, never substitute an unknown ID as a public label."""
        for actor_id, reference in self.actors:
            if actor_id == identity:
                return reference
        raise ValueError("Unknown canonical actor reference")
