from dataclasses import dataclass

from ...state.contracts import SessionState
from ...state.encode.contracts import EncodedState
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    encoded: EncodedState | None = None
