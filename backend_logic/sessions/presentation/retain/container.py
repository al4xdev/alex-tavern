from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import JsonValue

from .contracts import Input

type Stage = Literal["empty", "loaded", "updated", "written"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    document: dict[str, JsonValue] | None = None
    stage: Stage = "empty"
