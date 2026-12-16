from dataclasses import dataclass
from typing import Literal

from backend_logic.world.scene.presence.contracts import Presence

from ...state.contracts import SessionState
from .contracts import Input, Output

type Stage = Literal["empty", "loaded", "prepared", "published", "settled"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    restored_presence: Presence | None = None
    draft: SessionState | None = None
    output: Output | None = None
    stage: Stage = "empty"
