from dataclasses import dataclass, field

from ...contracts import CommandFile
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    checked_names: bool = False
    values: dict[str, str] | None = None
    files: dict[str, CommandFile] = field(default_factory=dict)
    files_done: bool = False
