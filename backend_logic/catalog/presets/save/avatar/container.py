from dataclasses import dataclass
from typing import Literal

from ...contracts import AvatarDefinition
from .contracts import Dimensions


@dataclass
class Container:
    input: AvatarDefinition | None = None
    data: bytes | None = None
    dimensions: Dimensions | None = None
    admitted: Literal[True] | None = None
    sha256: str | None = None
