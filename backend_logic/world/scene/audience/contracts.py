from dataclasses import dataclass
from typing import Literal

from ...characters.contracts import ActorId
from ..contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    """Private ordinary-record scoping, NOT authoritative admitted-event bypass.

    Caller already admitted requested identities against its current operation.
    None means public intent, not a guarantee that all cast can hear. No control
    lookup here: author is a stable registered actor supplied by its actual owner.
    """

    scene: Scene
    cast: tuple[ActorId, ...]
    author: ActorId
    requested: tuple[ActorId, ...] | None


@dataclass(frozen=True, repr=False)
class Audience:
    recipients: tuple[ActorId, ...] | None
    origin: Literal["whisper", "zone"]
