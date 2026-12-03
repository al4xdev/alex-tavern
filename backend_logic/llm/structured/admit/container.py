from dataclasses import dataclass, field
from typing import Literal

from ..value.contracts import CheckedValue
from .contracts import Input


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    root_checked: Literal[True] | None = None
    checked: CheckedValue | None = field(default=None, repr=False)
    schema_processed: Literal[True] | None = None
