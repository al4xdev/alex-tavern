from dataclasses import dataclass

from ..contracts import FrontState
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    draft: FrontState | None = None
    reconciled: bool = False
