from dataclasses import dataclass

from ..encode.contracts import EncodedLine
from .contracts import Input, Receipt


@dataclass(repr=False)
class Container:
    input: Input | None = None
    relative: str | None = None
    line: EncodedLine | None = None
    receipt: Receipt | None = None
