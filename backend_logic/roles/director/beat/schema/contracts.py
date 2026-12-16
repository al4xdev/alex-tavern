from dataclasses import dataclass

from backend_logic.roles.director.physical.capture.contracts import PhysicalContext


@dataclass(frozen=True, repr=False)
class Input:
    """Public names only: internal ids never reach the schema the model reads.

    `pressure_requested` (a non-control UPCOMING EVENT) makes `manifested_event_index`
    required, as the Source did.
    """

    present_public_names: tuple[str, ...]
    forced_public_speaker: str | None
    physical_context: PhysicalContext
    pressure_requested: bool
