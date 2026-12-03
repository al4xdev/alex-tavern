from dataclasses import dataclass
from urllib.parse import SplitResult

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    parsed: SplitResult | None = None
    transport_host: str | None = None
    relative: bool | None = None
    admitted: bool = False
