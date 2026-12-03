from dataclasses import dataclass

from ...state.contracts import SessionId, SessionState
from ..contracts import ReaderState


@dataclass(repr=False)
class Container:
    input: SessionId | None = None
    state: SessionState | None = None
    projected: ReaderState | None = None
    output: ReaderState | None = None
