"""Actual application leaves: resource ordering, partial acquisition and owner availability.

These are finite trusted-port fakes, not an HTTP application, reference-counted lease or
cancellation-resistant drain. Provider membership comes from the built-in provider seam.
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
from backend_logic.runtime.providers.builtin import run as builtin_providers
from backend_logic.runtime.providers.contracts import Provider
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry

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
        document["model"] = "seam-selected-model"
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


def reject_http(request: httpx.Request) -> httpx.Response:
    raise AssertionError("Lifecycle fixture must not dispatch HTTP")


class Client(httpx.AsyncClient):
    def __init__(self, events: list[str], failure: CloseFailure) -> None:
        super().__init__(transport=httpx.MockTransport(reject_http))
        self.events, self.failure = events, failure
        self.close_attempts = 0
        self.borrowed: list[RuntimeState] = []

    async def aclose(self) -> None:
        self.close_attempts += 1
        self.events.append("client-close")
        # Availability is withdrawn before the owned close is awaited.
        for runtime in self.borrowed:
            assert not runtime.lifetime.available
        if self.failure == "error":
            raise SyntheticError("client-close")
        if self.failure == "cancel":
            raise asyncio.CancelledError("client-close")
        await super().aclose()


class ClientFactory:
    def __init__(
        self,
        events: list[str],
        store: FileStore,
        *,
        construction_failure: bool = False,
        close_failure: CloseFailure = "none",
    ) -> None:
        self.events, self.store = events, store
        self.construction_failure, self.close_failure = construction_failure, close_failure
        self.clients: list[Client] = []

    def __call__(self) -> httpx.AsyncClient:
        # The client is opened only after configuration was durably selected.
        assert self.store.path("config.json").is_file()
        self.events.append("client-open")
        if self.construction_failure:
            raise SyntheticError("client-constructor")
        client = Client(self.events, self.close_failure)
        self.clients.append(client)
        return client


def seam_replacement(monkeypatch: pytest.MonkeyPatch, events: list[str]) -> ReplacementLlama:
    replacement = ReplacementLlama()
    original = builtin_providers.run

    def seam() -> tuple[Provider, ...]:
        events.append("builtin-providers")
        first, second = original()
        assert type(first) is Llama and second.name == "deepseek"
        return (replacement, second)

    monkeypatch.setattr(builtin_providers, "run", seam)
    return replacement


async def test_success_reuses_loaded_config_but_acquires_fresh_ready_resources_per_lifetime(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    sink = Sink()
    clients = ClientFactory(events, FileStore(tmp_path))
    runtimes: list[RuntimeState] = []
    for _ in range(2):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(sink),
            client_factory=clients,
        ) as runtime:
            runtimes.append(runtime)
            clients.clients[-1].borrowed.append(runtime)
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
    assert first.client is not second.client
    assert first.locks is not second.locks and first.lifetime is not second.lifetime
    for old, new in zip(
        first.current.registry.entries, second.current.registry.entries, strict=True
    ):
        assert old is not new
    assert [client.close_attempts for client in clients.clients] == [1, 1]
    one_lifetime = ["client-open", "body", "client-close"]
    assert events == [
        "experience-sync",
        "experience-activate",
        "experience-environment",
        *one_lifetime,
        *one_lifetime,
    ]
    assert sink.records == []


async def test_seam_returned_membership_drives_real_config_and_captured_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    replacement = seam_replacement(monkeypatch, events)
    clients = ClientFactory(events, FileStore(tmp_path))
    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        installer=Installer(events),
        reporter=Reporter(),
        now=clock,
        evidence=Evidence(Sink()),
        client_factory=clients,
    ) as runtime:
        assert runtime.current.registry.entries[0] is replacement
        assert runtime.current.registry.specifications().entries[0] is replacement
        assert (
            runtime.current.stored.providers[ProviderId("llama_cpp")].settings.model
            == "seam-selected-model"
        )
        assert runtime.current.active.provider.settings.model == "seam-selected-model"
        assert capture(runtime).defaults.provider.settings.model == "seam-selected-model"
        persisted = runtime.store.read_json("config.json")
        assert isinstance(persisted, dict)
        provider_documents = persisted["providers"]
        assert isinstance(provider_documents, dict)
        llama = provider_documents["llama_cpp"]
        assert isinstance(llama, dict) and llama["model"] == "seam-selected-model"
    assert events.index("builtin-providers") < events.index("client-open")
    assert events.count("builtin-providers") == 1


async def test_seam_failure_publishes_no_registry_config_or_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []

    def failing() -> tuple[Provider, ...]:
        events.append("builtin-providers")
        raise SyntheticError("builtin")

    monkeypatch.setattr(builtin_providers, "run", failing)
    pipe = Pipe.get(Input(RuntimePaths(tmp_path, tmp_path))).open_storage()
    pipe.prepare_experience(installer=Installer(events), reporter=Reporter(), now=clock)
    try:
        with pytest.raises(SyntheticError, match="builtin"):
            pipe.register_providers()
        assert pipe.container.registry is None and pipe.container.binding is None
        assert pipe.container.client is None and pipe.container.runtime is None
        assert not FileStore(tmp_path).path("config.json").exists()
    finally:
        await pipe.close_client()
    assert events[-1] == "builtin-providers"


@pytest.mark.parametrize("document", [None, {"schema_version": 999}])
async def test_existing_invalid_config_is_not_rewritten_and_never_opens_client(
    tmp_path: Path, document: JsonValue
) -> None:
    store = FileStore(tmp_path)
    store.write_json("config.json", document)
    before = store.read_bytes("config.json")
    events: list[str] = []
    clients = ClientFactory(events, store)
    expected = ConfigError if document is None else SettingsError
    with pytest.raises(expected):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=clients,
        ):
            raise AssertionError("Invalid configuration cannot publish runtime")
    assert store.read_bytes("config.json") == before
    assert clients.clients == [] and "client-close" not in events
    assert events[-1] == "experience-environment"


async def test_client_constructor_failure_closes_nothing_that_was_not_returned(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    clients = ClientFactory(events, FileStore(tmp_path), construction_failure=True)
    with pytest.raises(SyntheticError, match="constructor"):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=clients,
        ):
            raise AssertionError("Unreturned resource cannot publish a runtime")
    assert clients.clients == [] and "client-close" not in events
    assert events[-1] == "client-open"


@pytest.mark.parametrize("failure", ["error", "cancel"])
async def test_failed_client_close_invalidates_borrowed_scopes_before_await(
    tmp_path: Path, failure: CloseFailure
) -> None:
    events: list[str] = []
    clients = ClientFactory(events, FileStore(tmp_path), close_failure=failure)
    error = asyncio.CancelledError if failure == "cancel" else SyntheticError
    runtimes: list[RuntimeState] = []
    try:
        with pytest.raises(error):
            async with application(
                Input(RuntimePaths(tmp_path, tmp_path)),
                installer=Installer(events),
                reporter=Reporter(),
                now=clock,
                evidence=Evidence(Sink()),
                client_factory=clients,
            ) as runtime:
                assert runtime.lifetime.available
                runtimes.append(runtime)
                clients.clients[0].borrowed.append(runtime)
                borrowed = capture(runtime)
        client = clients.clients[0]
        assert not borrowed.lifetime.available and not client.is_closed
        assert client.close_attempts == 1
        assert events[-1] == "client-close"
        with pytest.raises(RuntimeUnavailableError):
            capture(runtimes[0])
    finally:
        # Fixture disposal only: production's failed close was attempted once, never retried.
        if clients.clients:
            await httpx.AsyncClient.aclose(clients.clients[0])


async def test_cancelled_body_awaits_owned_teardown_without_claiming_shielding(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    clients = ClientFactory(events, FileStore(tmp_path))
    entered = asyncio.Event()
    parked = asyncio.Event()

    async def operate() -> None:
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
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
    assert events[-1] == "client-close"
    assert clients.clients[0].is_closed and clients.clients[0].close_attempts == 1


async def test_deferred_experience_still_starts_without_success_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    seam_replacement(monkeypatch, events)
    reporter = Reporter()
    clients = ClientFactory(events, FileStore(tmp_path))
    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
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
    assert events[:3] == ["experience-sync", "builtin-providers", "client-open"]


async def test_corrupt_experience_marker_fails_before_provider_registration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("plugins/bootstrap.json", b"invalid json")
    events: list[str] = []
    seam_replacement(monkeypatch, events)
    clients = ClientFactory(events, store)
    with pytest.raises(json.JSONDecodeError):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=clients,
        ):
            raise AssertionError("Corrupt marker must not produce a runtime")
    assert events == [] and clients.clients == []
    assert not store.path("config.json").exists()


async def test_default_factory_has_no_provider_base_and_cannot_dispatch_in_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_http(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        raise AssertionError("No network is authorized by this default-client fixture")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_http)
    events: list[str] = []
    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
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
    with pytest.raises(RuntimeError, match="completed Experience bootstrap"):
        pipe.register_providers()

    def unopened() -> httpx.AsyncClient:
        raise AssertionError("Must reject incomplete config before calling factory")

    with pytest.raises(RuntimeError, match="registered provider membership"):
        pipe.load_configuration()
    with pytest.raises(RuntimeError, match="selected configuration"):
        pipe.open_client(factory=unopened)
    with pytest.raises(RuntimeError, match="complete owned resources"):
        pipe.bind_runtime(evidence=Evidence(Sink()))
    await pipe.close_client()
    assert pipe.container.registry is None and pipe.container.client is None
    assert pipe.container.runtime is None and pipe.container.sink is None


@pytest.mark.parametrize("client_failure", [False, True])
async def test_body_and_cleanup_failures_keep_nested_finally_exception_order(
    tmp_path: Path, client_failure: bool
) -> None:
    events: list[str] = []
    clients = ClientFactory(
        events, FileStore(tmp_path), close_failure="error" if client_failure else "none"
    )
    last_error = "client-close" if client_failure else "body"
    try:
        with pytest.raises(SyntheticError, match=f"^{last_error}$") as raised:
            async with application(
                Input(RuntimePaths(tmp_path, tmp_path)),
                installer=Installer(events),
                reporter=Reporter(),
                now=clock,
                evidence=Evidence(Sink()),
                client_factory=clients,
            ) as runtime:
                borrowed = capture(runtime)
                events.append("body")
                raise SyntheticError("body")
        client = clients.clients[0]
        assert client.close_attempts == 1
        assert events[-2:] == ["body", "client-close"]
        assert not borrowed.lifetime.available
        if client_failure:
            context = raised.value.__context__
            assert isinstance(context, SyntheticError) and str(context) == "body"
    finally:
        if clients.clients and not clients.clients[0].is_closed:
            await httpx.AsyncClient.aclose(clients.clients[0])


async def test_completed_acquisition_cannot_reregister_reopen_or_rebind(tmp_path: Path) -> None:
    events: list[str] = []
    clients = ClientFactory(events, FileStore(tmp_path))
    pipe = Pipe.get(Input(RuntimePaths(tmp_path, tmp_path))).open_storage()
    pipe.prepare_experience(installer=Installer(events), reporter=Reporter(), now=clock)
    try:
        pipe.register_providers().load_configuration().open_client(factory=clients).bind_runtime(
            evidence=Evidence(Sink())
        )
        runtime = pipe.materialize()
        with pytest.raises(RuntimeError, match="must precede"):
            pipe.register_providers()
        with pytest.raises(RuntimeError, match="already been acquired"):
            pipe.open_client(factory=clients)
        with pytest.raises(RuntimeError, match="already been constructed"):
            pipe.bind_runtime(evidence=Evidence(Sink()))
        assert pipe.materialize() is runtime
        assert events.count("client-open") == 1
    finally:
        await pipe.close_client()
    assert clients.clients[0].close_attempts == 1


async def test_evidence_binds_exact_owned_storage_and_locks_after_client(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    sink = Sink()
    clients = ClientFactory(events, FileStore(tmp_path))
    evidence = Evidence(sink, events=events)
    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        installer=Installer(events),
        reporter=Reporter(),
        now=clock,
        evidence=evidence,
        client_factory=clients,
    ) as runtime:
        assert evidence.bind_attempts == 1
        assert evidence.store is runtime.store and evidence.locks is runtime.locks
        assert runtime.sink is sink and capture(runtime).sink is sink
        assert events[-2:] == ["client-open", "evidence-bind"]
    assert events[-1] == "client-close"
    assert evidence.bind_attempts == 1 and sink.records == []


@pytest.mark.parametrize("failure", ["error", "cancel"])
async def test_evidence_binding_failure_closes_acquired_client_without_runtime_publication(
    tmp_path: Path, failure: Literal["error", "cancel"]
) -> None:
    events: list[str] = []
    clients = ClientFactory(events, FileStore(tmp_path))
    evidence = Evidence(Sink(), events=events, failure=failure)
    error = asyncio.CancelledError if failure == "cancel" else SyntheticError
    with pytest.raises(error, match="evidence-bind"):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=evidence,
            client_factory=clients,
        ):
            raise AssertionError("Failed evidence binding must not publish runtime")
    client = clients.clients[0]
    assert evidence.store is not None and evidence.locks is not None
    assert evidence.bind_attempts == client.close_attempts == 1 and client.is_closed
    assert events[-3:] == ["client-open", "evidence-bind", "client-close"]
