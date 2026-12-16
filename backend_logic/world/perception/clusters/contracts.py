from dataclasses import dataclass

from ...characters.contracts import ActorId, Character
from ...scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    scene: Scene
    characters: dict[ActorId, Character]
    viewers: frozenset[ActorId] | None = None


@dataclass(frozen=True, repr=False)
class Output:
    clusters: tuple[tuple[ActorId, ...], ...]
    perceptible_cast: frozenset[ActorId]
    visible_body_cast: frozenset[ActorId]
