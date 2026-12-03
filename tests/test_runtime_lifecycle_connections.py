"""Actual application leaves: resource ordering, partial acquisition and owner availability.

These are finite trusted-port fakes, not a plugin loader, callback exactly-once proof,
HTTP application, reference-counted lease or cancellation-resistant drain.
"""

import asyncio
import json
from pathlib import Path
from typing import Literal

import httpx
import pytest
from test_runtime_ownership_connections import Installer, Sink, clock

from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.contracts import (
    Input,
    ModelBinding,
    Plugins,
    RuntimeState,
    RuntimeUnavailableError,
)
from backend_logic.runtime.application.pipeline import Pipe
from backend_logic.runtime.application.run import run as application
from backend_logic.runtime.bootstrap.experience.contracts import Failure
from backend_logic.runtime.config.application.contracts import SettingsError
from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.providers.contracts import ProviderId
from backend_logic.runtime.paths import RuntimePaths
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry

type FailurePoint = Literal["none", "boot", "cleanup", "bind", "shutdown"]
type CloseFailure = Literal["none", "error", "cancel"]


class SyntheticError(RuntimeError):
    pass


class Evidence:
    """Pure finite binding witness, not an implemented journal or another resource owner."""

    def __init__(
        self,
        sink: Sink,
        *,
        events: list[str] | None = None,
        failure: Literal["none", "error", "cancel"] = "none",
    ) -> None:
        self.sink, self.events, self.failure = sink, events, failure
        self.store: FileStore | None = None
        self.locks: LockRegistry | None = None
        self.bind_attempts = 0

    def bind(self, *, store: FileStore, locks: LockRegistry) -> Sink:
        assert self.store is None and self.locks is None
        self.store, self.locks = store, locks
        self.bind_attempts += 1
        if self.events is not None:
            self.events.append("evidence-bind")
        if self.failure == "error":
            raise SyntheticError("evidence-bind")
        if self.failure == "cancel":
            raise asyncio.CancelledError("evidence-bind")
        return self.sink


class ReplacementLlama(Llama):
    def default_document(self) -> JsonValue:
        document = super().default_document()
        assert isinstance(document, dict)
        document["model"] = "plugin-selected-model"
        return document


class Reporter:
    def __init__(self) -> None:
        self.failures: list[Failure] = []

    def deferred(self, failure: Failure, *, cause: Exception) -> None:
        assert isinstance(cause, SyntheticError)
        self.failures.append(failure)


class DeferredInstaller(Installer):
    def sync_hub(self, *, force: bool) -> None:
        super().sync_hub(force=force)
        raise SyntheticError("offline synthetic installer")


class PluginOwner:
    def __init__(
        self,
        events: list[str],
        store: FileStore,
        locks: LockRegistry,
        failure: FailurePoint,
        cancelled: bool,
        replace_provider: bool,
    ) -> None:
        self.events, self.store, self.locks = events, store, locks
        self.event_start = len(events)
        self.failure, self.cancelled = failure, cancelled
        self.replacement = ReplacementLlama() if replace_provider else None
        self.host: RuntimeState | None = None
        self.borrowed: ModelBinding | None = None
        self.initial: Registry | None = None
        self.returned: Registry | None = None
        self.cleanup_started = asyncio.Event()
        self.cleanup_release: asyncio.Event | None = None
        self.shutdown_attempts = 0
        try:
            self.config_before: bytes | None = store.read_bytes("config.json")
        except FileNotFoundError:
            self.config_before = None

    def fail_at(self, point: FailurePoint) -> None:
        if self.failure == point:
            if self.cancelled:
                raise asyncio.CancelledError(point)
            raise SyntheticError(point)

    def unchanged_config(self) -> None:
        if self.config_before is None:
            assert not self.store.path("config.json").exists()
        else:
            assert self.store.read_bytes("config.json") == self.config_before

    def boot(self, initial: Registry) -> None:
        assert self.host is None and "client-open" not in self.events[self.event_start :]
        assert tuple(item.name for item in initial.entries) == ("llama_cpp", "deepseek")
        self.unchanged_config()
        self.events.append("plugins-boot")
        self.initial = initial
        self.fail_at("boot")

    async def cleanup_failed_setups(self) -> Registry:
        assert self.host is None and "client-open" not in self.events[self.event_start :]
        self.unchanged_config()
        self.events.append("failed-cleanup")
        self.cleanup_started.set()
        if self.cleanup_release is not None:
            await self.cleanup_release.wait()
        self.fail_at("cleanup")
        initial = self.initial
        assert initial is not None
        self.returned = (
            initial
            if self.replacement is None
            else Registry((self.replacement, initial.entries[1]))
        )
        return self.returned

    def bind_host(self, runtime: RuntimeState) -> None:
        assert runtime.store is self.store and runtime.locks is self.locks
        assert runtime.current.registry is self.returned
        assert self.store.path("config.json").is_file()
        assert not runtime.client.is_closed and runtime.lifetime.available
        self.host = runtime
        self.borrowed = capture(runtime)
        self.events.append("bind-host")
        self.fail_at("bind")

    async def shutdown(self) -> None:
        self.shutdown_attempts += 1
        if self.host is not None:
            assert self.host.lifetime.available and not self.host.client.is_closed
        self.events.append("plugins-shutdown")
        self.fail_at("shutdown")


class Factory:
    def __init__(
        self,
        events: list[str],
        failure: FailurePoint = "none",
        *,
        cancelled: bool = False,
        construction_failure: bool = False,
        replace_provider: bool = False,
    ) -> None:
        self.events, self.failure = events, failure
        self.cancelled, self.construction_failure = cancelled, construction_failure
        self.replace_provider = replace_provider
        self.owners: list[PluginOwner] = []

    def create(self, *, store: FileStore, locks: LockRegistry) -> Plugins:
        self.events.append("plugins-construct")
        if self.construction_failure:
            raise SyntheticError("constructor")
        owner = PluginOwner(
            self.events, store, locks, self.failure, self.cancelled, self.replace_provider
        )
        self.owners.append(owner)
        return owner


def reject_http(request: httpx.Request) -> httpx.Response:
    raise AssertionError("Lifecycle fixture must not dispatch HTTP")


class Client(httpx.AsyncClient):
    def __init__(self, events: list[str], plugins: Factory, failure: CloseFailure) -> None:
        super().__init__(transport=httpx.MockTransport(reject_http))
        self.events, self.plugins, self.failure = events, plugins, failure
        self.close_attempts = 0

    async def aclose(self) -> None:
        self.close_attempts += 1
        self.events.append("client-close")
        host = self.plugins.owners[-1].host
        if host is not None:
            assert not host.lifetime.available
        if self.failure == "error":
            raise SyntheticError("client-close")
        if self.failure == "cancel":
            raise asyncio.CancelledError("client-close")
        await super().aclose()


class ClientFactory:
    def __init__(
        self,
        events: list[str],
        plugins: Factory,
        *,
        construction_failure: bool = False,
        close_failure: CloseFailure = "none",
    ) -> None:
        self.events, self.plugins = events, plugins
        self.construction_failure, self.close_failure = construction_failure, close_failure
        self.clients: list[Client] = []

    def __call__(self) -> httpx.AsyncClient:
        owner = self.plugins.owners[-1]
        assert owner.host is None and owner.store.path("config.json").is_file()
        assert self.events[-1] == "failed-cleanup"
        self.events.append("client-open")
        if self.construction_failure:
            raise SyntheticError("client-constructor")
        client = Client(self.events, self.plugins, self.close_failure)
        self.clients.append(client)
        return client


async def test_success_reuses_loaded_config_but_acquires_fresh_ready_resources_per_lifetime(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    plugins, sink = Factory(events), Sink()
    clients = ClientFactory(events, plugins)
    runtimes: list[RuntimeState] = []
    for _ in range(2):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            plugins=plugins,
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(sink),
            client_factory=clients,
        ) as runtime:
            runtimes.append(runtime)
            borrowed = capture(runtime)
            assert borrowed.client is runtime.client and borrowed.sink is sink
            assert borrowed.registry is runtime.current.registry
            assert borrowed.lifetime is runtime.lifetime and borrowed.lifetime.available
            assert runtime.client.base_url == httpx.URL("") and not runtime.client.is_closed
            assert borrowed.defaults.provider.name == "llama_cpp"
            events.append("body")
        assert not runtime.lifetime.available and runtime.client.is_closed
        with pytest.raises(RuntimeUnavailableError):
            capture(runtime)
    first, second = runtimes
    assert first.client is not second.client and first.plugins is not second.plugins
    assert first.locks is not second.locks and first.lifetime is not second.lifetime
    for old, new in zip(
        first.current.registry.entries, second.current.registry.entries, strict=True
    ):
        assert old is not new
    assert [client.close_attempts for client in clients.clients] == [1, 1]
    assert [owner.shutdown_attempts for owner in plugins.owners] == [1, 1]
    one_lifetime = [
        "plugins-construct",
        "plugins-boot",
        "failed-cleanup",
        "client-open",
        "bind-host",
        "body",
        "plugins-shutdown",
        "client-close",
    ]
    assert events == [
        "experience-sync",
        "experience-activate",
        "experience-environment",
        *one_lifetime,
        *one_lifetime,
    ]
    assert sink.records == []


@pytest.mark.parametrize("point", ["boot", "cleanup", "bind", "shutdown"])
@pytest.mark.parametrize("cancelled", [False, True])
async def test_partial_boot_bind_and_shutdown_errors_preserve_order_and_propagate(
    tmp_path: Path, point: FailurePoint, cancelled: bool
) -> None:
    events: list[str] = []
    plugins = Factory(events, point, cancelled=cancelled)
    clients = ClientFactory(events, plugins)
    error = asyncio.CancelledError if cancelled else SyntheticError
    with pytest.raises(error):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            plugins=plugins,
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=clients,
        ):
            assert point == "shutdown"
            events.append("body")
    owner = plugins.owners[0]
    assert owner.shutdown_attempts == 1
    if point in ("boot", "cleanup"):
        assert owner.host is None and clients.clients == []
        assert not FileStore(tmp_path).path("config.json").exists()
        assert events[-1] == "plugins-shutdown"
    else:
        assert owner.host is not None and owner.borrowed is not None
        assert not owner.host.lifetime.available and not owner.borrowed.lifetime.available
        assert clients.clients[0].is_closed and clients.clients[0].close_attempts == 1
        assert events[-2:] == ["plugins-shutdown", "client-close"]
        with pytest.raises(RuntimeUnavailableError):
            capture(owner.host)
    assert ("failed-cleanup" in events) == (point != "boot")


async def test_cleanup_failure_does_not_publish_a_preawait_registry(tmp_path: Path) -> None:
    events: list[str] = []
    plugins = Factory(events, "cleanup", replace_provider=True)
    pipe = Pipe.get(Input(RuntimePaths(tmp_path, tmp_path))).open_storage()
    pipe.prepare_experience(installer=Installer(events), reporter=Reporter(), now=clock)
    pipe.construct_plugins(factory=plugins)
    try:
        with pytest.raises(SyntheticError, match="cleanup"):
            await pipe.boot_plugins()
        owner = plugins.owners[0]
        assert pipe.container.registry is None and owner.returned is None
        assert owner.initial is not None
        assert pipe.container.binding is None and pipe.container.client is None
        assert pipe.container.runtime is None
    finally:
        await pipe.close_plugins()
        await pipe.close_client()
    assert owner.shutdown_attempts == 1


async def test_config_waits_for_membership_changed_after_cleanup_await(tmp_path: Path) -> None:
    events: list[str] = []
    plugins = Factory(events, replace_provider=True)
    pipe = Pipe.get(Input(RuntimePaths(tmp_path, tmp_path))).open_storage()
    pipe.prepare_experience(installer=Installer(events), reporter=Reporter(), now=clock)
    pipe.construct_plugins(factory=plugins)
    owner = plugins.owners[0]
    release = asyncio.Event()
    owner.cleanup_release = release
    boot = asyncio.create_task(pipe.boot_plugins())
    try:
        await asyncio.wait_for(owner.cleanup_started.wait(), timeout=2)
        assert owner.initial is not None and owner.returned is None
        assert pipe.container.registry is None and pipe.container.binding is None
        assert pipe.container.client is None and pipe.container.runtime is None
        assert not owner.store.path("config.json").exists()
        release.set()
        await boot
        assert pipe.container.registry is owner.returned
        assert owner.returned is not None and owner.returned is not owner.initial
        assert owner.returned.entries[0] is owner.replacement
        pipe.load_configuration()
        assert pipe.container.binding is not None
        assert pipe.container.binding.registry is owner.returned
        assert pipe.container.binding.active.provider.settings.model == "plugin-selected-model"
    finally:
        if not boot.done():
            boot.cancel()
        await asyncio.gather(boot, return_exceptions=True)
        await pipe.close_plugins()
        await pipe.close_client()
    assert owner.shutdown_attempts == 1


async def test_plugin_returned_membership_drives_real_config_and_captured_defaults(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    plugins = Factory(events, replace_provider=True)
    clients = ClientFactory(events, plugins)
    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        plugins=plugins,
        installer=Installer(events),
        reporter=Reporter(),
        now=clock,
        evidence=Evidence(Sink()),
        client_factory=clients,
    ) as runtime:
        owner = plugins.owners[0]
        assert runtime.current.registry is owner.returned
        assert runtime.current.registry.entries[0] is owner.replacement
        assert runtime.current.registry.specifications().entries[0] is owner.replacement
        assert (
            runtime.current.stored.providers[ProviderId("llama_cpp")].settings.model
            == "plugin-selected-model"
        )
        assert runtime.current.active.provider.settings.model == "plugin-selected-model"
        assert capture(runtime).defaults.provider.settings.model == "plugin-selected-model"
        assert owner.initial is not None
        assert type(owner.initial.entries[0]) is Llama
        persisted = runtime.store.read_json("config.json")
        assert isinstance(persisted, dict)
        provider_documents = persisted["providers"]
        assert isinstance(provider_documents, dict)
        llama = provider_documents["llama_cpp"]
        assert isinstance(llama, dict) and llama["model"] == "plugin-selected-model"


@pytest.mark.parametrize("document", [None, {"schema_version": 999}])
async def test_existing_invalid_config_is_not_rewritten_and_never_opens_client(
    tmp_path: Path, document: JsonValue
) -> None:
    store = FileStore(tmp_path)
    store.write_json("config.json", document)
    before = store.read_bytes("config.json")
    events: list[str] = []
    plugins = Factory(events)
    clients = ClientFactory(events, plugins)
    expected = ConfigError if document is None else SettingsError
    with pytest.raises(expected):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            plugins=plugins,
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=clients,
        ):
            raise AssertionError("Invalid configuration cannot publish runtime")
    assert store.read_bytes("config.json") == before
    assert clients.clients == [] and plugins.owners[0].shutdown_attempts == 1
    assert events[-2:] == ["failed-cleanup", "plugins-shutdown"]


@pytest.mark.parametrize("plugin_constructor", [True, False])
async def test_constructor_failure_only_closes_resources_that_were_returned(
    tmp_path: Path, plugin_constructor: bool
) -> None:
    events: list[str] = []
    plugins = Factory(events, construction_failure=plugin_constructor)
    clients = ClientFactory(events, plugins, construction_failure=not plugin_constructor)
    with pytest.raises(SyntheticError, match="constructor"):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            plugins=plugins,
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=clients,
        ):
            raise AssertionError("Unreturned resource cannot publish a runtime")
    assert clients.clients == [] and "client-close" not in events
    if plugin_constructor:
        assert plugins.owners == [] and "plugins-shutdown" not in events
    else:
        assert plugins.owners[0].shutdown_attempts == 1
        assert events[-2:] == ["client-open", "plugins-shutdown"]


@pytest.mark.parametrize("failure", ["error", "cancel"])
async def test_failed_client_close_invalidates_borrowed_scopes_before_await(
    tmp_path: Path, failure: CloseFailure
) -> None:
    events: list[str] = []
    plugins = Factory(events)
    clients = ClientFactory(events, plugins, close_failure=failure)
    error = asyncio.CancelledError if failure == "cancel" else SyntheticError
    try:
        with pytest.raises(error):
            async with application(
                Input(RuntimePaths(tmp_path, tmp_path)),
                plugins=plugins,
                installer=Installer(events),
                reporter=Reporter(),
                now=clock,
                evidence=Evidence(Sink()),
                client_factory=clients,
            ) as runtime:
                assert runtime.lifetime.available
        owner, client = plugins.owners[0], clients.clients[0]
        assert owner.borrowed is not None and owner.host is not None
        assert not owner.borrowed.lifetime.available and not client.is_closed
        assert owner.shutdown_attempts == client.close_attempts == 1
        assert events[-2:] == ["plugins-shutdown", "client-close"]
        with pytest.raises(RuntimeUnavailableError):
            capture(owner.host)
    finally:
        # Fixture disposal only: production's failed close was attempted once, never retried.
        if clients.clients:
            await httpx.AsyncClient.aclose(clients.clients[0])


async def test_cancelled_body_awaits_owned_teardown_without_claiming_shielding(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    plugins = Factory(events)
    clients = ClientFactory(events, plugins)
    entered = asyncio.Event()
    parked = asyncio.Event()

    async def operate() -> None:
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            plugins=plugins,
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=clients,
        ):
            entered.set()
            await parked.wait()

    task = asyncio.create_task(operate())
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert events[-2:] == ["plugins-shutdown", "client-close"]
    assert clients.clients[0].is_closed and clients.clients[0].close_attempts == 1


async def test_deferred_experience_still_boots_without_success_marker(tmp_path: Path) -> None:
    events: list[str] = []
    plugins, reporter = Factory(events), Reporter()
    clients = ClientFactory(events, plugins)
    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        plugins=plugins,
        installer=DeferredInstaller(events),
        reporter=reporter,
        now=clock,
        evidence=Evidence(Sink()),
        client_factory=clients,
    ) as runtime:
        assert not runtime.store.path("plugins/bootstrap.json").exists()
        assert runtime.store.path("config.json").is_file()
        assert runtime.lifetime.available
    assert len(reporter.failures) == 1 and reporter.failures[0].stage == "hub_sync"
    assert events[:3] == ["experience-sync", "plugins-construct", "plugins-boot"]


async def test_corrupt_experience_marker_fails_before_plugin_construction(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("plugins/bootstrap.json", b"invalid json")
    events: list[str] = []
    plugins = Factory(events)
    clients = ClientFactory(events, plugins)
    with pytest.raises(json.JSONDecodeError):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            plugins=plugins,
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=clients,
        ):
            raise AssertionError("Corrupt marker must not produce a runtime")
    assert events == [] and plugins.owners == [] and clients.clients == []


async def test_default_factory_has_no_provider_base_and_cannot_dispatch_in_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_http(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        raise AssertionError("No network is authorized by this default-client fixture")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_http)
    events: list[str] = []
    plugins = Factory(events)
    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        plugins=plugins,
        installer=Installer(events),
        reporter=Reporter(),
        now=clock,
        evidence=Evidence(Sink()),
    ) as runtime:
        assert type(runtime.client) is httpx.AsyncClient
        assert runtime.client.base_url == httpx.URL("")
        assert not runtime.client.is_closed
        assert runtime.current.active.provider.settings.api_base == "http://localhost:8888/v1"
    assert runtime.client.is_closed and not runtime.lifetime.available


async def test_preconditions_do_not_acquire_or_invent_resources() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="constructed owner"):
        await pipe.boot_plugins()

    def unopened() -> httpx.AsyncClient:
        raise AssertionError("Must reject incomplete config before calling factory")

    with pytest.raises(RuntimeError, match="selected configuration"):
        pipe.open_client(factory=unopened)
    with pytest.raises(RuntimeError, match="complete owned resources"):
        pipe.bind_runtime(evidence=Evidence(Sink()))
    await pipe.close_plugins()
    await pipe.close_client()
    assert pipe.container.plugins is None and pipe.container.client is None
    assert pipe.container.runtime is None and not pipe.container.host_bound


@pytest.mark.parametrize("plugin_failure", [False, True])
@pytest.mark.parametrize("client_failure", [False, True])
async def test_body_and_cleanup_failures_keep_nested_finally_exception_order(
    tmp_path: Path, plugin_failure: bool, client_failure: bool
) -> None:
    events: list[str] = []
    plugins = Factory(events, "shutdown" if plugin_failure else "none")
    clients = ClientFactory(events, plugins, close_failure="error" if client_failure else "none")
    last_error = "client-close" if client_failure else "shutdown" if plugin_failure else "body"
    try:
        with pytest.raises(SyntheticError, match=f"^{last_error}$") as raised:
            async with application(
                Input(RuntimePaths(tmp_path, tmp_path)),
                plugins=plugins,
                installer=Installer(events),
                reporter=Reporter(),
                now=clock,
                evidence=Evidence(Sink()),
                client_factory=clients,
            ):
                events.append("body")
                raise SyntheticError("body")
        owner, client = plugins.owners[0], clients.clients[0]
        assert owner.shutdown_attempts == client.close_attempts == 1
        assert events[-3:] == ["body", "plugins-shutdown", "client-close"]
        assert owner.borrowed is not None and not owner.borrowed.lifetime.available
        if client_failure or plugin_failure:
            context = raised.value.__context__
            assert isinstance(context, SyntheticError)
            assert str(context) == ("shutdown" if client_failure and plugin_failure else "body")
    finally:
        if clients.clients and not clients.clients[0].is_closed:
            await httpx.AsyncClient.aclose(clients.clients[0])


async def test_completed_acquisition_cannot_reboot_reopen_or_rebind(tmp_path: Path) -> None:
    events: list[str] = []
    plugins = Factory(events)
    clients = ClientFactory(events, plugins)
    pipe = Pipe.get(Input(RuntimePaths(tmp_path, tmp_path))).open_storage()
    pipe.prepare_experience(installer=Installer(events), reporter=Reporter(), now=clock)
    pipe.construct_plugins(factory=plugins)
    try:
        await pipe.boot_plugins()
        pipe.load_configuration().open_client(factory=clients).bind_runtime(
            evidence=Evidence(Sink())
        )
        runtime = pipe.materialize()
        with pytest.raises(RuntimeError, match="must precede"):
            await pipe.boot_plugins()
        with pytest.raises(RuntimeError, match="already been acquired"):
            pipe.open_client(factory=clients)
        with pytest.raises(RuntimeError, match="already been constructed"):
            pipe.bind_runtime(evidence=Evidence(Sink()))
        assert pipe.materialize() is runtime
        assert events.count("plugins-boot") == events.count("client-open") == 1
        assert events.count("bind-host") == 1
    finally:
        try:
            await pipe.close_plugins()
        finally:
            await pipe.close_client()
    assert clients.clients[0].close_attempts == plugins.owners[0].shutdown_attempts == 1


async def test_evidence_binds_exact_owned_storage_and_locks_before_plugin_host(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    plugins, sink = Factory(events), Sink()
    clients = ClientFactory(events, plugins)
    evidence = Evidence(sink, events=events)
    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        plugins=plugins,
        installer=Installer(events),
        reporter=Reporter(),
        now=clock,
        evidence=evidence,
        client_factory=clients,
    ) as runtime:
        assert evidence.bind_attempts == 1
        assert evidence.store is runtime.store and evidence.locks is runtime.locks
        assert plugins.owners[0].store is evidence.store
        assert plugins.owners[0].locks is evidence.locks
        assert runtime.sink is sink and capture(runtime).sink is sink
        assert events[-3:] == ["client-open", "evidence-bind", "bind-host"]
    assert events[-2:] == ["plugins-shutdown", "client-close"]
    assert evidence.bind_attempts == 1 and sink.records == []


@pytest.mark.parametrize("failure", ["error", "cancel"])
async def test_evidence_binding_failure_closes_acquired_resources_without_host_publication(
    tmp_path: Path, failure: Literal["error", "cancel"]
) -> None:
    events: list[str] = []
    plugins = Factory(events)
    clients = ClientFactory(events, plugins)
    evidence = Evidence(Sink(), events=events, failure=failure)
    error = asyncio.CancelledError if failure == "cancel" else SyntheticError
    with pytest.raises(error, match="evidence-bind"):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            plugins=plugins,
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=evidence,
            client_factory=clients,
        ):
            raise AssertionError("Failed evidence binding must not publish runtime")
    owner, client = plugins.owners[0], clients.clients[0]
    assert evidence.store is owner.store and evidence.locks is owner.locks
    assert evidence.bind_attempts == owner.shutdown_attempts == client.close_attempts == 1
    assert owner.host is None and owner.borrowed is None and client.is_closed
    assert events[-4:] == ["client-open", "evidence-bind", "plugins-shutdown", "client-close"]
