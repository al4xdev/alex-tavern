from dataclasses import dataclass, field
from typing import Literal

from backend_logic.runtime.config.active.request.contracts import RequestDefaults

from .contracts import Input, TargetConfiguration


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    snapshot: RequestDefaults | None = field(default=None, repr=False)
    endpoint_admitted: Literal[True] | None = None
    bound: TargetConfiguration | None = field(default=None, repr=False)
