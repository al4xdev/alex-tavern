from dataclasses import dataclass

from backend_logic.roles.director.prompts.user.history.contracts import UserHistory
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..prefix.contracts import PrefixProbe


@dataclass
class Container:
    input: InputDraft | None = None
    prefix: PrefixProbe | None = None
    history: UserHistory | None = None
