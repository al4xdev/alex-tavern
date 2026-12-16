from dataclasses import dataclass

from ...contracts import MessageDocument
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    declared: tuple[MessageDocument, ...] | None = None
    checked: bool = False
