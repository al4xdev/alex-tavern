from dataclasses import dataclass

from backend_logic.roles.director.local.capture.contracts import LocalContext
from backend_logic.roles.director.physical.capture.contracts import PhysicalContext

from ..planning.contracts import PlannedProbe


@dataclass(frozen=True, repr=False)
class CapturedProbe:
    """Private captures; no messages, estimation or agency dispatch."""

    planning: PlannedProbe
    physical: PhysicalContext
    local: LocalContext | None
