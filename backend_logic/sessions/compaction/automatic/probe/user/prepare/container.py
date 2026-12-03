from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.prepare.contracts import PreparedContext
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ...system.contracts import SystemProbe


@dataclass
class Container:
    input: InputDraft | None = None
    system: SystemProbe | None = None
    context: PreparedContext | None = None
