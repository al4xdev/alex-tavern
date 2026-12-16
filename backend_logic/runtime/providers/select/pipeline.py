from typing import Self

from ..contracts import Provider, Registry, RegistryError
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = Input(initial.name, Registry(tuple(initial.registry.entries)))
        return pipe

    def validate_membership(self) -> Self:
        """Require requested ID and all entry IDs nonblank strings, no duplicate IDs.

        Preserve exact nonblank spelling. No provider behavior/defaults/resource lookup.
        Invalid membership fails fixed RegistryError before any effect.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Provider membership requires input")
        try:
            names = tuple(provider.name for provider in initial.registry.entries)
            if (
                not isinstance(initial.name, str)
                or not initial.name.strip()
                or any(not isinstance(name, str) or not name.strip() for name in names)
                or len(set(names)) != len(names)
            ):
                raise RegistryError()
        except Exception:
            raise RegistryError() from None
        self.container.admitted_entries = initial.registry.entries
        return self

    def select(self) -> Self:
        """Select exact requested ID or fixed RegistryError; no implicit default/fallback.

        Preserve implementation object identity. A selected model may remain empty where
        provider policy allows it; this step does not use model catalog or entitlement.
        """
        initial, entries = self.container.input, self.container.admitted_entries
        if initial is None or entries is None:
            raise RuntimeError("Provider selection requires admitted membership")
        try:
            for provider in entries:
                if provider.name == initial.name:
                    self.container.provider = provider
                    return self
        except Exception:
            raise RegistryError() from None
        raise RegistryError()

    def materialize(self) -> Provider:
        if self.container.provider is None:
            raise RuntimeError("Provider selection requires a selected implementation")
        return self.container.provider
