from dataclasses import dataclass

from ..contracts import Provider
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    admitted_entries: tuple[Provider, ...] | None = None
    provider: Provider | None = None
