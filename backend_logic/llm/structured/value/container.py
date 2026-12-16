from dataclasses import dataclass, field
from typing import Literal

from .contracts import Input, Path


@dataclass(frozen=True)
class ForbiddenProperty:
    # Keep the failure in traversal order, after any earlier recursive child work.
    path: Path = field(repr=False)


type Child = Input | ForbiddenProperty


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    local_checked: Literal[True] | None = None
    children: tuple[Child, ...] | None = field(default=None, repr=False)
    children_checked: Literal[True] | None = None
