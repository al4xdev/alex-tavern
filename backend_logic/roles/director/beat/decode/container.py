from dataclasses import dataclass

from ..contracts import DirectorBeatProposal
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    keys_checked: bool = False
    proposal: DirectorBeatProposal | None = None
