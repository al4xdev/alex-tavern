from dataclasses import dataclass

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    relative_path: str | None = None
    removed: bool | None = None
