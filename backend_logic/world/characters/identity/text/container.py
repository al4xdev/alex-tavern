from dataclasses import dataclass

from ...contracts import ActorId
from ...perspective import PersonView
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    people: dict[ActorId, PersonView] | None = None
    projected: str | None = None
    confirmed: bool = False
