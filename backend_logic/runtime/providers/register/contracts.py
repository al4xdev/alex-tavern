from dataclasses import dataclass, field

from ..contracts import Provider, Registry


@dataclass(frozen=True, repr=False)
class Input:
    registry: Registry
    provider: Provider = field(repr=False)
