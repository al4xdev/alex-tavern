from dataclasses import dataclass

from backend_logic.catalog.presets.contracts import StoredAvatar
from backend_logic.world.characters.contracts import ActorId

from ...state.contracts import SessionId


@dataclass(frozen=True)
class Input:
    """Portraits a session's current reader may see (source src/reader_avatars.py).

    Only the viewer's OWN portrait is eligible: receipts establish dimensions such as
    posture, not visual identity, and directed audibility can deliver events without
    sight, so neither receipts, front membership nor identity knowledge may disclose
    another actor's illustration. `actor_id` None lists; a value serves one portrait.
    """

    session_id: SessionId
    actor_id: ActorId | None


@dataclass(frozen=True, repr=False)
class Portrait:
    actor_id: ActorId
    image: StoredAvatar


class PortraitUnavailableError(LookupError):
    """Not eligible for this reader, unlinked, or the linked preset has no avatar."""


class PortraitInvalidError(ValueError):
    """The linked preset name or stored avatar failed catalog validation."""
