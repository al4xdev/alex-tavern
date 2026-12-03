from dataclasses import dataclass

from ...state.contracts import SessionState
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    compaction_confirmed: bool = False
    state: SessionState | None = None
    input_attached: bool = False
