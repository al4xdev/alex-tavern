from typing import Self

from ..contracts import Registry, RegistryError
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = Input(Registry(tuple(initial.registry.entries)), initial.provider)
        return pipe

    def validate_identities(self) -> Self:
        """Require string/nonblank IDs and unique existing IDs; preserve exact nonblank spelling.

        Snapshot existing membership/name. No defaults/extension/endpoint/client/model
        methods or I/O. Invalid identifiers fail fixed RegistryError without their text.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Registration validation requires input")
        try:
            names = tuple(provider.name for provider in initial.registry.entries)
            name = initial.provider.name
            if (
                any(not isinstance(item, str) or not item.strip() for item in names)
                or len(set(names)) != len(names)
                or not isinstance(name, str)
                or not name.strip()
            ):
                raise RegistryError()
        except Exception:
            raise RegistryError() from None
        self.container.existing = initial.registry.entries
        self.container.name = name
        return self

    def register(self) -> Self:
        """Replace same ID in place, append new ID, preserving source dict insertion order.

        Produce a new Registry without mutating any prior snapshot/provider. Replacement
        is allowed, not duplicate-registration failure; snapshots do not roll back effects.
        """
        initial, existing, name = (
            self.container.input,
            self.container.existing,
            self.container.name,
        )
        if initial is None or existing is None or name is None:
            raise RuntimeError("Registration requires validated identities")
        try:
            replacement = tuple(
                initial.provider if provider.name == name else provider for provider in existing
            )
            if not any(provider.name == name for provider in existing):
                replacement += (initial.provider,)
        except Exception:
            raise RegistryError() from None
        self.container.output = Registry(replacement)
        return self

    def materialize(self) -> Registry:
        if self.container.output is None:
            raise RuntimeError("Registration requires completed membership")
        return self.container.output
