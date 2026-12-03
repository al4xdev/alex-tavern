from _thread import RLock
from collections.abc import Callable
from datetime import datetime
from typing import Self

import httpx

from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..bootstrap.experience.contracts import Installer, Reporter
from ..bootstrap.experience.run import run as bootstrap_experience
from ..config.active.run import run as select_active
from ..config.load.run import run as load_configuration
from ..providers.contracts import Registry
from .container import Container
from .contracts import ConfigurationBinding, EvidenceFactory, Input, PluginFactory, RuntimeState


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

    def construct_plugins(self, *, factory: PluginFactory) -> Self:
        if (
            self.container.experience is None
            or self.container.store is None
            or self.container.locks is None
        ):
            raise RuntimeError("Plugin construction requires completed Experience bootstrap")
        self.container.plugins = factory.create(
            store=self.container.store, locks=self.container.locks
        )
        return self

    async def boot_plugins(self) -> Self:
        """Boot fresh ready builtins; retain final registry only AFTER awaited cleanup.

        Preserve Source order; no configuration/client/host yet. If boot or cleanup raises
        (including cancellation), enclosing lifetime still attempts shutdown on retained
        plugin instance. No fallback registry, re-boot or rollback of external effects.
        """
        plugins = self.container.plugins
        if plugins is None:
            raise RuntimeError("Plugin boot requires the constructed owner")
        if (
            self.container.registry is not None
            or self.container.binding is not None
            or self.container.client is not None
            or self.container.runtime is not None
        ):
            raise RuntimeError("Plugin boot must precede configuration and client acquisition")
        plugins.boot(Registry((Llama(), DeepSeek())))
        self.container.registry = await plugins.cleanup_failed_setups()
        return self

    def load_configuration(self) -> Self:
        if (
            self.container.store is None
            or self.container.registry is None
            or self.container.config_lock is None
        ):
            raise RuntimeError("Configuration load requires booted provider membership")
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
        Retain it immediately for cleanup even if later binding/host/frontend mounting fails.
        """
        if self.container.binding is None:
            raise RuntimeError("Client construction requires selected configuration")
        if self.container.client is not None:
            raise RuntimeError("Application client has already been acquired")
        self.container.client = factory()
        return self

    def bind_runtime(self, *, evidence: EvidenceFactory) -> Self:
        """Bind evidence to owned store/locks, construct runtime, then bind plugin host once.

        Retain runtime BEFORE bind_host, so a failing bind still invalidates retained model
        scopes during teardown. Evidence binding is pure/private, not a durable journal.
        No HTTP mount, session load, role construction or plugin operation context here.
        """
        initial = self.container.input
        store, locks = self.container.store, self.container.locks
        config_lock, binding = self.container.config_lock, self.container.binding
        client, plugins = self.container.client, self.container.plugins
        if (
            initial is None
            or store is None
            or locks is None
            or config_lock is None
            or binding is None
            or client is None
            or plugins is None
        ):
            raise RuntimeError("Runtime binding requires complete owned resources")
        if self.container.runtime is not None or self.container.host_bound:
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
            plugins=plugins,
            sink=self.container.sink,
        )
        plugins.bind_host(self.container.runtime)
        self.container.host_bound = True
        return self

    def materialize(self) -> RuntimeState:
        if self.container.runtime is None or not self.container.host_bound:
            raise RuntimeError("Application result requires a bound host")
        return self.container.runtime

    async def close_plugins(self) -> None:
        """Attempt once if construction returned, including partial boot/bind failures.

        Do not swallow Exception/BaseException or retry shutdown. Client remains available
        during plugin shutdown; nested finally in run always attempts its own client close.
        """
        if self.container.plugins is not None:
            await self.container.plugins.shutdown()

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
