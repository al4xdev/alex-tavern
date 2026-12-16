from dataclasses import dataclass

from ...characters.contracts import ActorId
from .contracts import Input, Presence


@dataclass(repr=False)
class Container:
    input: Input | None = None
    actors: list[ActorId] | None = None
    output: Presence | None = None
