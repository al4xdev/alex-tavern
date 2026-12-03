from dataclasses import dataclass, field
from typing import Literal

from .contracts import Input, PluginEvent

type Stage = Literal["empty", "done"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    events: tuple[PluginEvent, ...] = field(default_factory=tuple)
    stage: Stage = "empty"
