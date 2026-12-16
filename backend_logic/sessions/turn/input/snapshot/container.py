from dataclasses import dataclass

from ....state.contracts import SessionState
from ....state.history import UndoSnapshot


@dataclass(repr=False)
class Container:
    input: SessionState | None = None
    snapshot: UndoSnapshot | None = None
