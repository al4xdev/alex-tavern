from __future__ import annotations

from _thread import RLock
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from backend_logic.llm.evidence.contracts import Sink
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..config.active.contracts import ActiveConfiguration
from ..config.active.request.contracts import RequestDefaults
from ..config.contracts import Configuration
from ..paths import RuntimePaths
from ..providers.contracts import Registry


@dataclass(frozen=True)
class Input:
    # Trusted existing private roots. Discovery/creation and HTTP routing are separate owners.
    paths: RuntimePaths


@dataclass
class Lifetime:
    """Owner availability, not reference counting or a cancellation-resistant lease drain.

    The application caller MUST finish/cancel and await operations before leaving its
    lifetime, as an HTTP lifespan's draining owner does. Borrowers never close the client
    or change its base/transports/hooks. Calls cannot be started after availability ends.
    """

    available: bool = True


@dataclass(frozen=True, repr=False)
class ConfigurationBinding:
    """One private publication pointer; nested admitted records remain owner-only mutable data."""

    stored: Configuration
    active: ActiveConfiguration
    registry: Registry


@dataclass(frozen=True, repr=False)
class ModelBinding:
    """Detached operation defaults with borrowed lifetime-stable client/provider/sink identities.

    Capture at operation entry, BEFORE waiting for a session lock. Pass the same binding
    into that operation's hook model context; never re-read the current host there.
    No GameState, permission, session-lock, agency or privacy authority is implied.
    """

    defaults: RequestDefaults
    registry: Registry
    client: httpx.AsyncClient
    sink: Sink
    lifetime: Lifetime


class EvidenceFactory(Protocol):
    """Bind private evidence to THIS runtime's storage/locks, without I/O or new resources.

    A sink owns each append's transient handles; this port does not secretly allocate
    another runtime/lock registry, background writer or independently closable resource.
    Durable journal encoding/append/read is still a separate unimplemented owner.
    """

    def bind(self, *, store: FileStore, locks: LockRegistry) -> Sink: ...


class Plugins(Protocol):
    """Trusted lifecycle port, NOT an implemented plugin loader or a sandbox.

    Boot owns partial setup; cleanup returns final ready membership AFTER its callbacks,
    not a pre-await snapshot. Failure does not roll back provider-object/plugin effects.
    shutdown must handle partial boot. No
    host/model operation context exists during boot or failed-setup cleanup. HTTP
    routers are mounted by the frontend after this owner binds host, before traffic.
    """

    def boot(self, initial: Registry) -> None: ...
    async def cleanup_failed_setups(self) -> Registry: ...
    def bind_host(self, runtime: RuntimeState) -> None: ...
    async def shutdown(self) -> None: ...


class PluginFactory(Protocol):
    """Construct only after Experience bootstrap; constructor owns any failure before return."""

    def create(self, *, store: FileStore, locks: LockRegistry) -> Plugins: ...


@dataclass(repr=False)
class RuntimeState:
    """One runtime owner; no process-wide mutable session or Runner compatibility object.

    Configuration reads/replacement share config_lock. Operations capture ModelBinding
    rather than holding the mutable current pointer. Store/session locks/client/plugins
    survive config replacement. Resolve session IDs under their own transaction locks.
    """

    paths: RuntimePaths
    store: FileStore
    locks: LockRegistry
    config_lock: RLock
    current: ConfigurationBinding
    client: httpx.AsyncClient
    plugins: Plugins
    sink: Sink
    lifetime: Lifetime = field(default_factory=Lifetime)


class RuntimeUnavailableError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("Application resources are not available")
