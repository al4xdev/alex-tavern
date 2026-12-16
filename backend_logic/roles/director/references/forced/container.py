from dataclasses import dataclass

from .contracts import ForcedReference, Input


@dataclass
class Container:
    input: Input | None = None
    forced: ForcedReference | None = None
