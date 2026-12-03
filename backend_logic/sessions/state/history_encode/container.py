from dataclasses import dataclass

from ..history import InputHistory
from .contracts import HistoryImage


@dataclass(repr=False)
class Container:
    input: InputHistory | None = None
    output: HistoryImage | None = None
