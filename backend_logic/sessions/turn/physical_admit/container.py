from dataclasses import dataclass
from typing import Literal

from backend_logic.world.characters.contracts import ActorId, Body
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.physical.receipts import PhysicalReceipt

from .contracts import Input, PhysicalAdmission

type Stage = Literal["empty", "reads_checked", "bodies_checked", "applied"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    durable_state: DurableState | None = None
    receipts_by_event: dict[int, list[PhysicalReceipt]] | None = None
    bodies: dict[ActorId, Body] | None = None
    output: PhysicalAdmission | None = None
    stage: Stage = "empty"
