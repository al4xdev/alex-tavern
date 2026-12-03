from dataclasses import dataclass

from ...state.contracts import SessionState
from ...state.history import InputHistory, InputRecord
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    selected: bool = False
    owned: InputRecord | None = None
    checkpoint_confirmed: bool = False
    restored_history: InputHistory | None = None
    candidate: SessionState | None = None
    domain_restored: bool = False
