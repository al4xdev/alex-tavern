from dataclasses import dataclass

from backend_logic.runtime.config.providers.contracts import ProviderId

from ..contracts import Registry


@dataclass(frozen=True, repr=False)
class Input:
    name: ProviderId
    registry: Registry
