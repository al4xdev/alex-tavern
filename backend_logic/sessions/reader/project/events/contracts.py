from dataclasses import dataclass

from backend_logic.world.fronts.contracts import FrontState

from ..contracts import Scope


@dataclass(frozen=True, repr=False)
class Input:
    # No DurableState: last witnessed value must not be replaced by unseen writes.
    fronts: FrontState
    scope: Scope
