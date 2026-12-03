from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.hooks.pipeline import HookRegistry
from backend_logic.plugins.manifest.contracts import PluginManifest
from backend_logic.plugins.model.contracts import Model
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.runtime.providers.contracts import Provider
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class PluginSDK(Protocol):
    @property
    def plugin_id(self) -> PluginId: ...

    @property
    def hooks(self) -> HookRegistry: ...

    def register_provider(self, provider: Provider) -> None: ...

    def model_for(self, *, session_id: SessionId, turn_number: int) -> Model: ...


class PluginSetup(Protocol):
    def __call__(self, sdk: PluginSDK, /) -> None: ...


class PluginTeardown(Protocol):
    async def __call__(self) -> None: ...


@dataclass(frozen=True, repr=False)
class InstalledPlugin:
    manifest: PluginManifest
    setup: PluginSetup
    teardown: PluginTeardown | None = None


@dataclass(frozen=True, repr=False)
class Input:
    store: FileStore
    locks: LockRegistry
    clock: Clock
    plugins: tuple[InstalledPlugin, ...] = field(default_factory=tuple)
    experience_order: tuple[PluginId, ...] = field(default_factory=tuple)


type HostFactory = Callable[[FileStore, LockRegistry], RuntimeState]
