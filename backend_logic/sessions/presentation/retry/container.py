from dataclasses import dataclass
from typing import Literal

from ...state.contracts import SessionState
from ..contracts import RetainablePayload
from .contracts import Input

type Stage = Literal["empty", "loaded", "verified", "presented"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    payload: RetainablePayload | None = None
    output: RetainablePayload | None = None
    stage: Stage = "empty"
