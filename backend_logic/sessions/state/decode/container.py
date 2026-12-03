from dataclasses import dataclass

from ..contracts import SessionState
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    admitted: bool = False
