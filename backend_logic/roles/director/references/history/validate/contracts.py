from dataclasses import dataclass

from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.state.history import InputHistory


@dataclass(frozen=True, repr=False)
class Input:
    """Structurally admitted history; actor/audience references still require checking.

    Caller owns the history for this synchronous read. No current-control remap.
    This is not snapshot/physical-registry validation or model serialization.
    """

    references: References
    history: InputHistory
