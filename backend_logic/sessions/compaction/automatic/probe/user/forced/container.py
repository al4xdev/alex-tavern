from dataclasses import dataclass

from backend_logic.roles.director.references.forced.contracts import ForcedReference
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..prepare.contracts import PreparedProbe


@dataclass
class Container:
    input: InputDraft | None = None
    prepared: PreparedProbe | None = None
    forced: ForcedReference | None = None
