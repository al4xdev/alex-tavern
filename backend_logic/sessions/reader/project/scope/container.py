from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId

from ..contracts import Input
from .contracts import Identities


@dataclass(repr=False)
class Container:
    input: Input | None = None
    identities: Identities | None = None
    labels: dict[ActorId, str] | None = None
