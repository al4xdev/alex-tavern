from dataclasses import dataclass
from typing import Literal

from backend_logic.world.characters.contracts import ActorId

from ..capture.contracts import References


@dataclass(frozen=True, repr=False)
class Input:
    """Use admitted references; an explicit selection is not narrative focus or control."""

    references: References
    identity: ActorId | Literal["Narrator"] | None


@dataclass(frozen=True, repr=False)
class ForcedReference:
    """A resolved None is a valid result, not an unfinished pipeline."""

    public_reference: str | None
