from dataclasses import dataclass

from ..contracts import Proposal
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    arrivals: tuple[str, ...] | None = None
    departures: tuple[str, ...] | None = None
    output: Proposal | None = None
