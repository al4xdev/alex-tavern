from dataclasses import dataclass

from ....state.contracts import SessionState
from ..contracts import ResolvedInput


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    move: ResolvedInput
