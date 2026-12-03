from dataclasses import dataclass, field
from typing import Protocol

from backend_logic.llm.credentials.contracts import Resolver
from backend_logic.llm.request.contracts import Adapter
from backend_logic.llm.response.extract.contracts import Extractor

from ..config.providers.contracts import ProviderSpec
from ..config.providers.contracts import Registry as ConfigurationRegistry


class Provider(ProviderSpec, Adapter, Resolver, Extractor, Protocol):
    """One ready implementation identity across config, request, authorization and extraction.

    Registration/selection never calls these behavioral methods. No factory or hidden
    credential/model I/O is introduced. Implementations may own state: stable/coherent
    behavior throughout a call remains a runtime/plugin-owner precondition, not something
    a name or Protocol proves. Private config reaches the existing resolver explicitly.
    """


@dataclass(frozen=True, repr=False)
class Registry:
    """Immutable membership, not deep immutability of trusted provider objects.

    Registration returns a new snapshot; retaining an old snapshot rolls back membership
    only, not plugin effects or provider-object mutations. Runtime owns atomic publication,
    client lease, setup/cleanup and any synchronization. No provider is selected on import.
    """

    entries: tuple[Provider, ...] = field(repr=False)

    def specifications(self) -> ConfigurationRegistry:
        # Actual config decoder consumes exactly these implementation objects as specs.
        return ConfigurationRegistry(self.entries)


class RegistryError(ValueError):
    def __init__(self) -> None:
        super().__init__("Invalid provider registration or selection")
