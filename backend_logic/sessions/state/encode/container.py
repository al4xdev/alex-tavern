from dataclasses import dataclass

from ..contracts import SessionState
from .contracts import EncodedState


@dataclass(repr=False)
class Container:
    input: SessionState | None = None
    output: EncodedState | None = None
