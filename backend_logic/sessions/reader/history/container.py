from dataclasses import dataclass
from typing import Literal

from backend_logic.presentation.contracts import OutputTexts

from ...state.contracts import SessionState
from ..contracts import ReaderHistory
from .contracts import Input

type Stage = Literal["empty", "loaded", "selected", "transformed", "rendered"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    rows: list[ReaderHistory] | None = None
    selected: OutputTexts | None = None
    transformed: OutputTexts | None = None
    output: list[ReaderHistory] | None = None
    stage: Stage = "empty"
