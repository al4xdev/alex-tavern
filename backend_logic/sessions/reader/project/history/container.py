from dataclasses import dataclass

from ...contracts import ReaderHistory
from .contracts import Input, VisibleRecord


@dataclass(repr=False)
class Container:
    input: Input | None = None
    visible: list[VisibleRecord] | None = None
    output: list[ReaderHistory] | None = None
