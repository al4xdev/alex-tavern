from dataclasses import dataclass

from ...characters.contracts import ActorId
from .contracts import Audience, Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    others: set[ActorId] | None = None
    eligible: set[ActorId] | None = None
    audience: Audience | None = None
