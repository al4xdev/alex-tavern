from dataclasses import dataclass, field

from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId, Body
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.physical.receipts import PhysicalReceipt


class StalePhysicalSnapshotError(ValueError):
    """Captured input differs from admission state; this does not authorize a retry."""


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    proposal: DirectorBeatProposal
    context: PhysicalContext
    step: int


@dataclass(frozen=True, repr=False)
class PhysicalAdmission:
    durable_state: DurableState
    receipts_by_event: dict[int, list[PhysicalReceipt]] = field(default_factory=dict)
    bodies: dict[ActorId, Body] = field(default_factory=dict)
