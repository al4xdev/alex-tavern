from dataclasses import dataclass

from ..contracts import SessionId
from ..load.contracts import Output


@dataclass(repr=False)
class Container:
    input: SessionId | None = None
    output: Output | None = None
