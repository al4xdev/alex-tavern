from dataclasses import dataclass
from typing import Literal

from ..presentation.contracts import OpeningSuggestionsPayload
from ..state.contracts import SessionState
from .contracts import Input

type Stage = Literal["empty", "loaded", "generated", "presented"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    suggestions: list[str] | None = None
    output: OpeningSuggestionsPayload | None = None
    stage: Stage = "empty"
