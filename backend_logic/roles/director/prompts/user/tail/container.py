from dataclasses import dataclass
from typing import Literal

from .contracts import Input, UserPrompt


@dataclass
class Container:
    input: Input | None = None
    lines: list[str] | None = None
    prompt: UserPrompt | None = None
    stage: Literal["empty", "direction", "hint", "plugin", "routing", "joined"] = "empty"
