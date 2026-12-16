from dataclasses import dataclass

from ....state.history import InputHistory, InputRecord
from .contracts import Input, RestoredHistory


@dataclass(repr=False)
class Container:
    input: Input | None = None
    before: InputHistory | None = None
    prefix: InputHistory | None = None
    later: list[InputRecord] | None = None
    hashes_confirmed: bool = False
    output: RestoredHistory | None = None
