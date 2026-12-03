from dataclasses import dataclass
from typing import Literal

from .contracts import Event, Input


@dataclass
class Container:
    stage: Literal["empty", "selected", "user", "system"] = "empty"
    input: Input | None = None
    public: tuple[Event, ...] | None = None
    user: str | None = None
    system: str | None = None
