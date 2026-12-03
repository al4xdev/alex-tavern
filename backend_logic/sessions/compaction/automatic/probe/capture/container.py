from dataclasses import dataclass

from backend_logic.roles.director.local.capture.contracts import LocalContext
from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..planning.contracts import PlannedProbe


@dataclass
class Container:
    input: InputDraft | None = None
    planning: PlannedProbe | None = None
    physical: PhysicalContext | None = None
    selected_event_ids: tuple[str, ...] | None = None
    local: LocalContext | None = None
    local_captured: bool = False
