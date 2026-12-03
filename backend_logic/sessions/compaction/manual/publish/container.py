from dataclasses import dataclass

from ....publish.contracts import Output
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    binding_confirmed: bool = False
    output: Output | None = None
