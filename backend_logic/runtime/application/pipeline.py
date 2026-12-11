from _thread import RLock
from collections.abc import Callable
from datetime import datetime
from typing import Self

import httpx

from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..bootstrap.experience.contracts import Installer, Reporter
from ..bootstrap.experience.run import run as bootstrap_experience
from ..config.active.run import run as select_active
from ..config.load.run import run as load_configuration
from ..providers.builtin import run as builtin_providers
from ..providers.contracts import Registry
from ..providers.register import run as registering
from ..providers.register.contracts import Input as RegisterInput
from .container import Container
from .contracts import ConfigurationBinding, EvidenceFactory, Input, RuntimeState


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def open_storage(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Application storage requires explicit paths")
        self.container.store = FileStore(self.container.input.paths.data_root)
        self.container.locks = LockRegistry()
        self.container.config_lock = RLock()
        return self

    def prepare_experience(
        self, *, installer: Installer, reporter: Reporter, now: Callable[[], datetime]
    ) -> Self:
        if self.container.store is None:
            raise RuntimeError("Experience bootstrap requires storage")
        self.container.experience = bootstrap_experience(
            self.container.store, installer=installer, reporter=reporter, now=now
        )
        return self

    def register_providers(self) -> Self:
        """Register the built-in providers in order, before configuration and client.

        Each entry goes through `providers.register`, so names are validated and a
        repeated name replaces in place (Source adapter-dict semantics).
        """
        if self.container.experience is None:
            raise RuntimeError("Provider registration requires completed Experience bootstrap")
        if (
            self.container.registry is not None
            or self.container.binding is not None
            or self.container.client is not None
            or self.container.runtime is not None
        ):
            raise RuntimeError("Provider registration must precede configuration and client")
        registry = Registry(())
        for provider in builtin_providers.run():
            registry = registering.run(RegisterInput(registry, provider))
        self.container.registry = registry
        return self

    def load_configuration(self) -> Self:
        if (
            self.container.store is None
            or self.container.registry is None
            or self.container.config_lock is None
        ):
            raise RuntimeError("Configuration load requires registered provider membership")
        loaded = load_configuration(
            self.container.store,
            registry=self.container.registry.specifications(),
            lock=self.container.config_lock,
        )
        self.container.loaded = loaded
        self.container.binding = ConfigurationBinding(
            loaded.configuration, select_active(loaded.configuration), self.container.registry
        )
        return self

    def open_client(self, *, factory: Callable[[], httpx.AsyncClient]) -> Self:
        """Construct exactly once AFTER complete config selection. Default factory has NO base_url.

        Factory only creates the owned client, no credential/model I/O or hidden retries.
        Retain it immediately for cleanup even if later binding/frontend mounting fails.
        """
        if self.container.binding is None:
            raise RuntimeError("Client construction requires selected configuration")
        if self.container.client is not None:
            raise RuntimeError("Application client has already been acquired")
        self.container.client = factory()
        return self

    def bind_runtime(self, *, evidence: EvidenceFactory) -> Self:
        """Bind evidence to owned store/locks, then construct the runtime once.

        Evidence binding is pure/private, not a durable journal. No HTTP mount, session
        load or role construction here.
        """
        initial = self.container.input
        store, locks = self.container.store, self.container.locks
        config_lock, binding = self.container.config_lock, self.container.binding
        client = self.container.client
        if (
            initial is None
            or store is None
            or locks is None
            or config_lock is None
            or binding is None
            or client is None
        ):
            raise RuntimeError("Runtime binding requires complete owned resources")
        if self.container.runtime is not None:
            raise RuntimeError("Application runtime has already been constructed")
        if self.container.sink is not None:
            raise RuntimeError("Application evidence has already been bound")
        self.container.sink = evidence.bind(store=store, locks=locks)
        self.container.runtime = RuntimeState(
            paths=initial.paths,
            store=store,
            locks=locks,
            config_lock=config_lock,
            current=binding,
            client=client,
            sink=self.container.sink,
        )
        return self

    def materialize(self) -> RuntimeState:
        if self.container.runtime is None:
            raise RuntimeError("Application result requires a constructed runtime")
        return self.container.runtime

    async def close_client(self) -> None:
        """Invalidate runtime availability before awaiting owned client.aclose, if constructed.

        No client close after factory failure before return; no external-client ownership.
        Closure exceptions propagate; this is not cancellation shielding or lease draining.
        Never erase earlier known effects or pretend a failed close rolled anything back.
        """
        if self.container.runtime is not None:
            self.container.runtime.lifetime.available = False
        if self.container.client is not None:
            await self.container.client.aclose()
