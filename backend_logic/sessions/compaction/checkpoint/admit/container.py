from dataclasses import dataclass

from ....state.history import InputHistory
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    metadata_confirmed: bool = False
    output: InputHistory | None = None
