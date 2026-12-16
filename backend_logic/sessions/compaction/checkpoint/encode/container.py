from dataclasses import dataclass

from ..contracts import Checkpoint
from .contracts import EncodedCheckpoint


@dataclass(repr=False)
class Container:
    input: Checkpoint | None = None
    output: EncodedCheckpoint | None = None
