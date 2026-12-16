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
from backend_logic.runtime.application.contracts import EvidenceFactory, Input, RuntimeState
from backend_logic.runtime.application.pipeline import Pipe as ApplicationPipe
from backend_logic.runtime.application.run import run as application
from backend_logic.runtime.bootstrap.experience.contracts import ExperienceId, Failure
from backend_logic.runtime.config.encode.run import run as encode_config
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.pipeline import Pipe as ModelPipe
from backend_logic.runtime.model.run import run as model
from backend_logic.runtime.paths import RuntimePaths
from backend_logic.runtime.providers.builtin import run as builtin_providers
from backend_logic.runtime.providers.contracts import Provider, Registry
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry

type FailurePoint = Literal["body", "client"]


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
    def register(pipe: ApplicationPipe) -> ApplicationPipe:
        assert pipe.container.experience is not None and pipe.container.client is None
        assert pipe.container.registry is None and pipe.container.binding is None
        pipe.container.registry = Registry(builtin_providers.run())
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
        assert state.client is not None
        state.sink = evidence.bind(store=state.store, locks=state.locks)
        state.runtime = RuntimeState(
            state.input.paths,
            state.store,
            state.locks,
            state.config_lock,
            state.binding,
            state.client,
            state.sink,
        )
        return pipe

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

    monkeypatch.setattr(ApplicationPipe, "register_providers", register)
    monkeypatch.setattr(ApplicationPipe, "open_client", open_client)
    monkeypatch.setattr(ApplicationPipe, "bind_runtime", bind)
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
    sink = Sink()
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
        assert len(received) == 2
    assert not old.lifetime.available and old.client.is_closed
    assert events == [
        "experience-sync",
        "experience-activate",
        "experience-environment",
        "client-open",
        "client-close",
    ]


@pytest.mark.parametrize("failure", ["body", "client"])
@pytest.mark.parametrize("finite", [True, False])
async def test_partial_lifetime_closes_only_acquired_resources_in_source_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: FailurePoint, finite: bool
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    events: list[str] = []
    clients: list[Client] = []
    runtimes: list[RuntimeState] = []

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
            installer=Installer(events),
            reporter=Reporter(),
            now=clock,
            evidence=Evidence(Sink()),
            client_factory=client_factory,
        ) as runtime:
            runtimes.append(runtime)
            if failure == "body":
                raise SyntheticError("body")
    if failure == "client":
        assert not clients and not runtimes and "client-close" not in events
    else:
        assert len(clients) == 1 and clients[0].is_closed
        assert events[-1] == "client-close"
        assert len(runtimes) == 1 and not runtimes[0].lifetime.available


@pytest.mark.parametrize("finite", [True, False])
async def test_configuration_uses_membership_returned_by_the_builtin_provider_seam(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, finite: bool
) -> None:
    """The registry the configuration is admitted against is exactly what
    `runtime.providers.builtin.run` returned, in order, before any config exists."""
    if finite:
        finite_leaves(monkeypatch)
    events: list[str] = []

    class SeamLlama(Llama):
        def default_document(self) -> JsonValue:
            document = super().default_document()
            assert isinstance(document, dict)
            document["model"] = "seam-model"
            return document

    replacement = SeamLlama()

    def seam() -> tuple[Provider, ...]:
        assert not (tmp_path / "config.json").exists()
        events.append("builtin-providers")
        return (replacement, DeepSeek())

    monkeypatch.setattr(builtin_providers, "run", seam)

    def forbidden(item: httpx.Request) -> httpx.Response:
        raise AssertionError("Startup cannot dispatch a model")

    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        installer=Installer(events),
        reporter=Reporter(),
        now=clock,
        evidence=Evidence(Sink()),
        client_factory=lambda: Client(events, forbidden),
    ) as runtime:
        assert tuple(item.name for item in runtime.current.registry.entries) == (
            "llama_cpp",
            "deepseek",
        )
        assert runtime.current.registry.entries[0] is replacement
        assert runtime.current.active.provider.settings.model == "seam-model"
        assert capture(runtime).defaults.provider.settings.model == "seam-model"
    assert events.count("builtin-providers") == 1
