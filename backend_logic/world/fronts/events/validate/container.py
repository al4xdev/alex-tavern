from dataclasses import dataclass

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    shape_checked: bool = False
    receipts_checked: bool = False
