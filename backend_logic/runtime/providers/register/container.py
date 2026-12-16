from dataclasses import dataclass

from backend_logic.runtime.config.providers.contracts import ProviderId

from ..contracts import Provider, Registry
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    existing: tuple[Provider, ...] | None = None
    name: ProviderId | None = None
    output: Registry | None = None
