from dataclasses import dataclass

from ...structured.admit.contracts import DecodedJson
from .contracts import Input, Output


@dataclass
class Container:
    input: Input | None = None
    decoded: DecodedJson | None = None
    output: Output | None = None
