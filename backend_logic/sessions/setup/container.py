from dataclasses import dataclass
from typing import Literal

from ..reader.contracts import ReaderState
from ..state.contracts import SessionState
from .contracts import Input, Output, SetupField

type Stage = Literal["empty", "loaded", "unchanged", "prepared", "published", "settled"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state: SessionState | None = None
    changed_fields: tuple[SetupField, ...] = ()
    candidate: SessionState | None = None
    presented: ReaderState | None = None
    output: Output | None = None
    stage: Stage = "empty"
