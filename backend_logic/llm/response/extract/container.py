from dataclasses import dataclass, field
from typing import Literal

from .contracts import ExtractedResponse, Input


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    extracted: ExtractedResponse | None = field(default=None, repr=False)
    confirmed: Literal[True] | None = None
