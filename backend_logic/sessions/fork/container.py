from dataclasses import dataclass
from typing import Literal

from ..state.contracts import SessionId, SessionState
from .contracts import Input

type Stage = Literal["empty", "loaded", "copied", "published"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    source: SessionState | None = None
    new_id: SessionId | None = None
    stage: Stage = "empty"
