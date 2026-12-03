"""Coordinator finite lifetimes through real configuration, captured calls and storage."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
import pytest
from test_llm_exchange_connections import Bytes

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.call.contracts import Input as CallInput
from backend_logic.llm.evidence.contracts import SanitizedRecord
from backend_logic.llm.evidence.contracts import Sink as EvidenceSink
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.request.contracts import JsonObject, Message
from backend_logic.llm.target.contracts import ApiBase, ModelName
from backend_logic.llm.target.contracts import Input as TargetInput
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.configure.contracts import Input as ChangeInput
from backend_logic.runtime.application.configure.pipeline import Pipe as ChangePipe
from backend_logic.runtime.application.configure.run import run as configure
from backend_logic.runtime.application.contracts import (
    EvidenceFactory,
    Input,
    Plugins,
    RuntimeState,
)
from backend_logic.runtime.application.pipeline import Pipe as ApplicationPipe
from backend_logic.runtime.application.run import run as application
from backend_logic.runtime.bootstrap.experience.contracts import ExperienceId, Failure
from backend_logic.runtime.config.encode.run import run as encode_config
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.pipeline import Pipe as ModelPipe
from backend_logic.runtime.model.run import run as model
from backend_logic.runtime.paths import RuntimePaths
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry

type FailurePoint = Literal["none", "boot", "bind", "shutdown", "body", "client"]


class SyntheticError(RuntimeError):
    pass


class Sink:
    def __init__(self) -> None:
        self.records: list[SanitizedRecord] = []

    async def append(self, session_id: SessionId, record: SanitizedRecord) -> None:
        assert session_id == "session"
        self.records.append(record)


class Evidence:
    def __init__(self, sink: Sink) -> None:
        self.sink = sink
        self.store: FileStore | None = None
        self.locks: LockRegistry | None = None

    def bind(self, *, store: FileStore, locks: LockRegistry) -> EvidenceSink:
        assert self.store is None and self.locks is None
        self.store, self.locks = store, locks
        return self.sink


class Installer:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def sync_hub(self, *, force: bool) -> None:
        assert force
        self.events.append("experience-sync")

    def activate(self, experience_id: ExperienceId) -> None:
        assert experience_id == "before_the_war"
        self.events.append("experience-activate")

    def rebuild_environment(self) -> None:
        self.events.append("experience-environment")


class Reporter:
    def deferred(self, failure: Failure, *, cause: Exception) -> None:
        raise AssertionError("No deferred bootstrap in these finite cases") from cause


class PluginOwner:
    def __init__(self, events: list[str], store: FileStore, failure: FailurePoint) -> None:
        self.events, self.store, self.failure = events, store, failure
        self.host: RuntimeState | None = None
        self.registry: Registry | None = None

    def boot(self, initial: Registry) -> None:
        assert tuple(item.name for item in initial.entries) == ("llama_cpp", "deepseek")
        assert self.host is None and not self.store.path("config.json").exists()
        self.events.append("plugins-boot")
        if self.failure == "boot":
            raise SyntheticError("boot")
        self.registry = initial

    async def cleanup_failed_setups(self) -> Registry:
        assert self.host is None and not self.store.path("config.json").exists()
        self.events.append("failed-setup-cleanup")
        assert self.registry is not None
        return self.registry

    def bind_host(self, runtime: RuntimeState) -> None:
        assert runtime.store is self.store and not runtime.client.is_closed
        assert self.store.path("config.json").is_file()
        self.host = runtime
        self.events.append("bind-host")
        if self.failure == "bind":
            raise SyntheticError("bind")

    async def shutdown(self) -> None:
        if self.host is not None:
            assert self.host.lifetime.available and not self.host.client.is_closed
        self.events.append("plugins-shutdown")
        if self.failure == "shutdown":
            raise SyntheticError("shutdown")


class Factory:
    def __init__(self, events: list[str], failure: FailurePoint = "none") -> None:
        self.events, self.failure = events, failure
        self.owner: PluginOwner | None = None

    def create(self, *, store: FileStore, locks: LockRegistry) -> Plugins:
        assert store.path("plugins/bootstrap.json").is_file()
        self.events.append("plugins-construct")
        self.owner = PluginOwner(self.events, store, self.failure)
        return self.owner


class Client(httpx.AsyncClient):
    def __init__(
        self, events: list[str], handler: Callable[[httpx.Request], httpx.Response]
    ) -> None:
        super().__init__(transport=httpx.MockTransport(handler))
        self.events = events

    async def aclose(self) -> None:
        self.events.append("client-close")
        await super().aclose()


def finite_leaves(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boot(pipe: ApplicationPipe) -> ApplicationPipe:
        plugins = pipe.container.plugins
        assert isinstance(plugins, PluginOwner) and pipe.container.client is None
        plugins.boot(Registry((Llama(), DeepSeek())))
        pipe.container.registry = await plugins.cleanup_failed_setups()
        return pipe

    def open_client(
        pipe: ApplicationPipe, *, factory: Callable[[], httpx.AsyncClient]
    ) -> ApplicationPipe:
        assert (
            pipe.container.binding is not None
            and pipe.container.binding.active.provider.name == "llama_cpp"
        )
        pipe.container.client = factory()
        return pipe

    def bind(pipe: ApplicationPipe, *, evidence: EvidenceFactory) -> ApplicationPipe:
        state = pipe.container
        assert state.input is not None and state.store is not None and state.locks is not None
        assert state.config_lock is not None and state.binding is not None
        assert state.client is not None and state.plugins is not None
        state.sink = evidence.bind(store=state.store, locks=state.locks)
        state.runtime = RuntimeState(
            state.input.paths,
            state.store,
            state.locks,
            state.config_lock,
            state.binding,
            state.client,
            state.plugins,
            state.sink,
        )
        state.plugins.bind_host(state.runtime)
        state.host_bound = True
        return pipe

    async def close_plugins(pipe: ApplicationPipe) -> None:
        if pipe.container.plugins is not None:
            await pipe.container.plugins.shutdown()

    async def close_client(pipe: ApplicationPipe) -> None:
        if pipe.container.runtime is not None:
            pipe.container.runtime.lifetime.available = False
        if pipe.container.client is not None:
            await pipe.container.client.aclose()

    def publish(pipe: ChangePipe) -> ChangePipe:
        state = pipe.container
        assert state.runtime is not None and state.binding is not None and state.effects is not None
        assert state.effects.replacement is not None and state.effects.replacement.durable
        assert state.binding.active.provider.settings.model == "next-model"
        state.stage = "publish"
        state.runtime.current = state.binding
        state.published = True
        return pipe

    def prepare_model(pipe: ModelPipe) -> ModelPipe:
        state = pipe.container
        assert state.binding is not None and state.input is not None
        defaults = state.binding.defaults
        assert defaults.provider.settings.model in ("", "next-model")
        assert defaults.provider.settings.api_base == "http://localhost:8888/v1"
        state.call = CallInput(
            TargetInput(
                defaults,
                ModelName(defaults.provider.settings.model),
                ApiBase("http://localhost:8888/v1"),
                False,
            ),
            state.input.request,
            state.input.observation,
            state.input.retries,
        )
        return pipe

    monkeypatch.setattr(ApplicationPipe, "boot_plugins", boot)
    monkeypatch.setattr(ApplicationPipe, "open_client", open_client)
    monkeypatch.setattr(ApplicationPipe, "bind_runtime", bind)
    monkeypatch.setattr(ApplicationPipe, "close_plugins", close_plugins)
    monkeypatch.setattr(ApplicationPipe, "close_client", close_client)
    monkeypatch.setattr(ChangePipe, "publish", publish)
    monkeypatch.setattr(ModelPipe, "prepare", prepare_model)


def clock() -> datetime:
    return datetime(2026, 10, 15, tzinfo=UTC)


def request() -> ModelInput:
    return ModelInput(
        Fresh((Message("user", "visible"),), JsonObject(), TokenCount(32), ""),
        Observation(SessionId("session"), 1, "narrator", "", "operation"),
        0,
    )


@pytest.mark.parametrize("finite", [True, False])
async def test_captured_operation_survives_config_switch_while_waiting_for_same_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, finite: bool
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    events: list[str] = []
    received: list[bytes] = []
    factory, sink = Factory(events), Sink()
    evidence = Evidence(sink)
    instruction = (
        "- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
        "use commas, periods, or parentheses instead."
    )

    def handle(item: httpx.Request) -> httpx.Response:
        expected_model = "" if not received else "next-model"
        body: dict[str, JsonValue] = {
            "model": expected_model,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": "visible"},
            ],
            "max_tokens": 32,
            "stream": False,
            "cache_prompt": True,
            "response_format": {"type": "json_object"},
        }
        assert item.content == json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        received.append(item.content)
        return httpx.Response(200, stream=Bytes(b'{"choices":[{"message":{"content":"{}"}}]}'))

    def client_factory() -> httpx.AsyncClient:
        assert (tmp_path / "config.json").is_file()
        events.append("client-open")
        return Client(events, handle)

    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        plugins=factory,
        installer=Installer(events),
        reporter=Reporter(),
        now=clock,
        evidence=evidence,
        client_factory=client_factory,
    ) as runtime:
        assert runtime.client.base_url == httpx.URL("")
        assert evidence.store is runtime.store and evidence.locks is runtime.locks
        assert runtime.sink is sink
        old = capture(runtime)
        old_current = runtime.current
        shared_lock = runtime.locks.session("session")
        await shared_lock.acquire()
        started = asyncio.Event()

        async def waiting_operation() -> None:
            started.set()
            async with shared_lock:
                result = await model(request(), binding=old)
                assert result.recovery.attempt_count == 1

        operation = asyncio.create_task(waiting_operation())
        await started.wait()
        try:
            document = encode_config(runtime.current.stored)
            providers = document["providers"]
            assert isinstance(providers, dict)
            local = providers["llama_cpp"]
            assert isinstance(local, dict)
            local["model"] = "next-model"
            changed = configure(ChangeInput(document), runtime=runtime)
            assert changed.effects.replacement is not None and changed.effects.replacement.durable
            assert runtime.current is not old_current
            assert old_current.active.provider.settings.model == ""
            assert old.defaults.provider.settings.model == ""
            assert runtime.locks.session("session") is shared_lock
            current = capture(runtime)
            assert current.defaults.provider.settings.model == "next-model"
            assert (
                current.client is old.client
                and current.registry is old.registry
                and current.sink is old.sink
            )
        finally:
            shared_lock.release()
            await operation
        async with shared_lock:
            await model(request(), binding=current)
        assert factory.owner is not None and factory.owner.host is runtime
        assert events.count("bind-host") == 1 and len(received) == 2
    assert not old.lifetime.available and old.client.is_closed
    assert events == [
        "experience-sync",
        "experience-activate",
        "experience-environment",
        "plugins-construct",
        "plugins-boot",
        "failed-setup-cleanup",
        "client-open",
        "bind-host",
        "plugins-shutdown",
        "client-close",
    ]


@pytest.mark.parametrize("failure", ["boot", "bind", "shutdown", "body", "client"])
@pytest.mark.parametrize("finite", [True, False])
async def test_partial_lifetime_closes_only_acquired_resources_in_source_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: FailurePoint, finite: bool
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    events: list[str] = []
    factory = Factory(events, failure)
    clients: list[Client] = []

    def forbidden(item: httpx.Request) -> httpx.Response:
        raise AssertionError("Lifecycle cannot dispatch a model")

    def client_factory() -> httpx.AsyncClient:
        events.append("client-open")
        if failure == "client":
            raise SyntheticError("client")
        client = Client(events, forbidden)
        clients.append(client)
        return client

    with pytest.raises(SyntheticError, match=failure):
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            plugins=factory,
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=client_factory,
        ):
            if failure == "body":
                raise SyntheticError("body")
    assert events.count("plugins-shutdown") == 1
    if failure in ("boot", "client"):
        assert not clients and "client-close" not in events
    else:
        assert len(clients) == 1 and clients[0].is_closed
        assert events[-2:] == ["plugins-shutdown", "client-close"]
        assert factory.owner is not None and factory.owner.host is not None
        assert not factory.owner.host.lifetime.available


@pytest.mark.parametrize("finite", [True, False])
async def test_configuration_uses_membership_returned_after_cleanup_await(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, finite: bool
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    events: list[str] = []
    entered, release = asyncio.Event(), asyncio.Event()
    factory = Factory(events)

    class CleanupLlama(Llama):
        def default_document(self) -> JsonValue:
            document = super().default_document()
            assert isinstance(document, dict)
            document["model"] = "cleanup-model"
            return document

    replacement = CleanupLlama()
    final = Registry((replacement, DeepSeek()))

    async def cleanup(owner: PluginOwner) -> Registry:
        assert owner.registry is not None and owner.registry is not final
        entered.set()
        await release.wait()
        assert not (tmp_path / "config.json").exists()
        events.append("failed-setup-cleanup")
        return final

    monkeypatch.setattr(PluginOwner, "cleanup_failed_setups", cleanup)

    def forbidden(item: httpx.Request) -> httpx.Response:
        raise AssertionError("Startup cannot dispatch a model")

    async def start() -> None:
        async with application(
            Input(RuntimePaths(tmp_path, tmp_path)),
            plugins=factory,
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=lambda: Client(events, forbidden),
        ) as runtime:
            assert runtime.current.registry is final
            assert runtime.current.registry.entries[0] is replacement
            assert runtime.current.active.provider.settings.model == "cleanup-model"
            assert capture(runtime).defaults.provider.settings.model == "cleanup-model"

    startup = asyncio.create_task(start())
    await entered.wait()
    try:
        assert factory.owner is not None and factory.owner.host is None
        assert not (tmp_path / "config.json").exists()
    finally:
        release.set()
        await startup
