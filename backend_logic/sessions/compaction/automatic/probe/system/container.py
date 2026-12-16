from dataclasses import dataclass

from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..capture.contracts import CapturedProbe


@dataclass
class Container:
    input: InputDraft | None = None
    captured: CapturedProbe | None = None
    references: References | None = None
    present_names: tuple[str, ...] | None = None
    system: str | None = None
