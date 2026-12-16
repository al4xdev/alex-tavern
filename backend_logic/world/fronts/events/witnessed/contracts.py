from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId

from ...contracts import FrontEvent


@dataclass(frozen=True, repr=False)
class Input:
    # Caller owns canonical admission/counters and registered viewer. No body/current world,
    # control, subject inference or prose-event multi-reader union enters here.
    events: list[FrontEvent]
    viewer_id: ActorId
