from dataclasses import dataclass
from typing import Literal

from ..compaction.checkpoint.contracts import Checkpoint
from ..state.contracts import SessionState
from .contracts import Input, Output
from .prepare.contracts import UndoDraft

type Stage = Literal[
    "empty",
    "loaded",
    "read",
    "prepared",
    "candidate",
    "admitted",
    "published",
    "observed",
    "settled",
]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    stage: Stage = "empty"
    state: SessionState | None = None
    checkpoint: Checkpoint | None = None
    draft: UndoDraft | None = None
    candidate: SessionState | None = None
    output: Output | None = None
