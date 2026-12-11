from dataclasses import dataclass
from typing import Literal

from ..state.contracts import SessionId, SessionState
from .contracts import Input, Setup

type Stage = Literal["empty", "resolved", "drafted", "settled", "published", "observed", "finished"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    config: Setup | None = None
    draft: SessionState | None = None
    committed: SessionState | None = None
    session_id: SessionId | None = None
    stage: Stage = "empty"
