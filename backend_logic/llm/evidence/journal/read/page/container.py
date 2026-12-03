from dataclasses import dataclass

from ...contracts import Page
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    relative: str | None = None
    page: Page | None = None
