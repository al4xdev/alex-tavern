from dataclasses import dataclass
from typing import Literal

from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.scene.presence.contracts import Presence

from ...state.contracts import SessionState
from ...state.history import PresenceEdit
from .contracts import Input, Output

type Stage = Literal["empty", "loaded", "admitted", "prepared", "published"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    presence: Presence | None = None
    fronts: FrontState | None = None
    before: Presence | None = None
    entry: PresenceEdit | None = None
    candidate: SessionState | None = None
    output: Output | None = None
    stage: Stage = "empty"
