from dataclasses import dataclass
from typing import Literal

from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.roles.director.local.capture.contracts import LocalContext

from .contracts import Input

type Stage = Literal["empty", "captured", "called", "admitted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    local: LocalContext | None = None
    proposal: DirectorBeatProposal | None = None
    stage: Stage = "empty"
