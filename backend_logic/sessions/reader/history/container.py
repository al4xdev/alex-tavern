from dataclasses import dataclass
from typing import Literal

from ...state.contracts import SessionState
from ..contracts import ReaderHistory
from .contracts import Input

type Stage = Literal["empty", "loaded", "projected", "presented"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    rows: list[ReaderHistory] | None = None
    output: list[ReaderHistory] | None = None
    stage: Stage = "empty"
