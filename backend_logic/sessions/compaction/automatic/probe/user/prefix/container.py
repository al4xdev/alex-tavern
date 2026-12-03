from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.prefix.contracts import UserPrefix
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..forced.contracts import ForcedProbe


@dataclass
class Container:
    input: InputDraft | None = None
    forced: ForcedProbe | None = None
    prefix: UserPrefix | None = None
