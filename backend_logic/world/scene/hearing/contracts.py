from dataclasses import dataclass

from ...characters.contracts import ActorId


@dataclass(frozen=True, repr=False)
class Input:
    zones: dict[str, list[str]]
    positions: dict[ActorId, str]
    witness: ActorId
    subject: ActorId
