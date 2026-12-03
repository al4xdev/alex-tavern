from dataclasses import dataclass

from backend_logic.world.physical.contracts import DurableState

from ...contracts import FrontState


@dataclass(frozen=True, repr=False)
class Input:
    # Requires front-record shape and an admitted canonical physical registry (unique
    # keys, matching entity identities, dimension/value shape and provenance). This
    # checks cross-record relationships, not the entire graph or world admission.
    fronts: FrontState
    world: DurableState
