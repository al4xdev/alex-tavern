from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.prepare.contracts import PreparedContext

from ...system.contracts import SystemProbe


@dataclass(frozen=True, repr=False)
class PreparedProbe:
    """Private prefix products; no complete user text, forced validation or estimation."""

    system: SystemProbe
    context: PreparedContext
