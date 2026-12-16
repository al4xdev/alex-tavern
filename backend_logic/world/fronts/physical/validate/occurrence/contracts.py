from dataclasses import dataclass

from backend_logic.world.physical.contracts import DurableState

from ....contracts import FrontEvent


@dataclass(frozen=True, repr=False)
class Input:
    # Caller owns registry admission; this child admits only occurrence relationships.
    event: FrontEvent
    world: DurableState
