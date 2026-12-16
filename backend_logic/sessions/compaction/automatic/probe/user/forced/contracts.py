from dataclasses import dataclass

from backend_logic.roles.director.references.forced.contracts import ForcedReference

from ..prepare.contracts import PreparedProbe


@dataclass(frozen=True, repr=False)
class ForcedProbe:
    """Private prefix through forced resolution; no complete user text or dispatch."""

    prepared: PreparedProbe
    forced: ForcedReference
