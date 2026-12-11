from dataclasses import dataclass
from typing import Literal

from ...state.contracts import SessionState
from ...state.history import CompactionEntry
from ..checkpoint.contracts import Checkpoint
from ..history.restore.contracts import RestoredHistory
from .contracts import Input, Output

type Stage = Literal[
    "empty", "loaded", "selected", "read", "history", "staged", "published", "settled", "observed"
]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    stage: Stage = "empty"
    state: SessionState | None = None
    entry: CompactionEntry | None = None
    checkpoint: Checkpoint | None = None
    history: RestoredHistory | None = None
    candidate: SessionState | None = None
    output: Output | None = None
    recorded: bool = False
