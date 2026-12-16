from dataclasses import dataclass
from typing import Literal

from ...characters.contracts import ActorId

type Presence = list[ActorId | Literal["Player"]]


@dataclass(frozen=True, repr=False)
class Input:
    """`requested` is untrusted text from an edit; `cast` is the session's canonical order."""

    requested: list[str]
    cast: tuple[ActorId, ...]
    controlled: ActorId
