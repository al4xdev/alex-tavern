"""Captured runtime operations and forward-only configuration effects, without SDK authority."""

import asyncio
import json
from _thread import RLock
from dataclasses import replace
from pathlib import Path
from typing import Literal

import httpx
import pytest
from test_llm_exchange_connections import Bytes

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.evidence.contracts import SanitizedRecord
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.request.contracts import JsonObject, Message
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.configure import pipeline as changing
from backend_logic.runtime.application.configure.contracts import ChangeError
from backend_logic.runtime.application.configure.contracts import Input as ChangeInput
from backend_logic.runtime.application.configure.contracts import Output as ChangeOutput
from backend_logic.runtime.application.configure.pipeline import Pipe as ChangePipe
from backend_logic.runtime.application.configure.run import run as configure
from backend_logic.runtime.application.contracts import (
    ConfigurationBinding,
    RuntimeState,
    RuntimeUnavailableError,
)
from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.run import run as select_active
from backend_logic.runtime.config.contracts import Configuration
from backend_logic.runtime.config.decode.run import run as decode_config
from backend_logic.runtime.config.defaults.run import run as defaults
from backend_logic.runtime.config.encode.run import run as encode_config
from backend_logic.runtime.config.load.run import run as load_config
from backend_logic.runtime.config.providers.contracts import Registry as Specifications
from backend_logic.runtime.config.providers.contracts import SecretName, TokenCount
from backend_logic.runtime.config.update.contracts import Effects, UpdateError
from backend_logic.runtime.config.update.contracts import Output as Saved
from backend_logic.runtime.config.update.run import run as persist_configuration
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.pipeline import Pipe as ModelPipe
from backend_logic.runtime.model.run import run as model
from backend_logic.runtime.paths import RuntimePaths
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)
from backend_logic.storage.locks import LockRegistry


class SyntheticError(RuntimeError):
    pass


class Plugins:
    """Already acquired owner; capture/configure/model must not repeat its lifecycle."""

    def boot(self, initial: Registry) -> None:
        raise AssertionError("Binding cannot boot plugins")

    async def cleanup_failed_setups(self) -> Registry:
        raise AssertionError("Binding cannot run setup cleanup")

    def bind_host(self, runtime: RuntimeState) -> None:
        raise AssertionError("Configuration replacement cannot rebind host")

    async def shutdown(self) -> None:
        raise AssertionError("Borrowers cannot shut down plugins")


class Sink:
    def __init__(self) -> None:
        self.records: list[SanitizedRecord] = []

    async def append(self, session_id: SessionId, record: SanitizedRecord) -> None:
        assert session_id == "binding-session"
        self.records.append(record)


class Store(FileStore):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.failure: Literal["none", "before", "after", "unknown"] = "none"
        self.writes = 0
        self.receipts: list[WriteReceipt] = []

    def write_json(self, relative: str, value: JsonValue) -> WriteReceipt:
        assert relative == "config.json"
        self.writes += 1
        if self.failure == "before":
            receipt = WriteReceipt(self.path(relative), PublicationStatus.NOT_PUBLISHED, None)
            self.receipts.append(receipt)
            raise AtomicWriteError(receipt, "synthetic-before")
        receipt = super().write_json(relative, value)
        self.receipts.append(receipt)
        if self.failure == "after":
            raise AtomicWriteError(receipt, "synthetic-after-durable")
        if self.failure == "unknown":
            raise SyntheticError("Receipt unavailable after actual persistence")
        return receipt


def runtime_for(store: Store, client: httpx.AsyncClient, *, persisted: bool = True) -> RuntimeState:
    registry = Registry((Llama(), DeepSeek()))
    specifications = registry.specifications()
    lock = RLock()
    stored = (
        load_config(store, registry=specifications, lock=lock).configuration
        if persisted
        else decode_config(defaults(specifications), registry=specifications)
    )
    return RuntimeState(
        RuntimePaths(store.root, store.root),
        store,
        LockRegistry(),
        lock,
        ConfigurationBinding(stored, select_active(stored), registry),
        client,
        Plugins(),
        Sink(),
    )


def submission(runtime: RuntimeState) -> dict[str, JsonValue]:
    document = encode_config(runtime.current.stored)
    providers = document["providers"]
    assert isinstance(providers, dict)
    local = providers["llama_cpp"]
    assert isinstance(local, dict)
    local["model"] = "next-model"
    local["api_base"] = "http://127.0.0.1:9999/v1"
    document["language"] = "English"
    return document


def request() -> ModelInput:
    # Generic calls retain turn zero; SDK's positive-turn admission is another owner.
    return ModelInput(
        Fresh((Message("user", "visible"),), JsonObject(), TokenCount(32)),
        Observation(SessionId("binding-session"), 0, "binding-test", "", "operation"),
        0,
    )


def forbidden(item: httpx.Request) -> httpx.Response:
    raise AssertionError("This boundary must not dispatch HTTP")


@pytest.mark.parametrize("next_provider", ["llama_cpp", "deepseek"])
async def test_old_and_new_bindings_cross_actual_gateway_after_same_session_lock(
    tmp_path: Path, next_provider: Literal["llama_cpp", "deepseek"]
) -> None:
    received: list[httpx.Request] = []
    instruction = (
        "- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
        "use commas, periods, or parentheses instead."
    )

    def handle(item: httpx.Request) -> httpx.Response:
        is_old = not received
        remote = not is_old and next_provider == "deepseek"
        language = "Portuguese" if is_old else "English"
        body: dict[str, JsonValue] = {
            "model": "" if is_old else "next-model",
            "messages": [
                {
                    "role": "system",
                    "content": f"- Always respond and write in {language}.\n{instruction}",
                },
                {"role": "user", "content": "visible"},
            ],
            "max_tokens": 8192 if remote else 32,
            "stream": False,
            "response_format": {"type": "json_object"},
        }
        if remote:
            body["thinking"] = {"type": "enabled"}
            body["reasoning_effort"] = "low"
        else:
            body["cache_prompt"] = True
        # Compare the complete wire document, including field ordering authored below.
        if not remote:
            body = {
                "model": body["model"],
                "messages": body["messages"],
                "max_tokens": 32,
                "stream": False,
                "cache_prompt": True,
                "response_format": {"type": "json_object"},
            }
        expected_base = (
            "http://localhost:8888/v1"
            if is_old
            else "https://api.deepseek.com"
            if remote
            else "http://127.0.0.1:9999/v1"
        )
        assert str(item.url) == expected_base + "/chat/completions"
        if remote:
            assert item.headers["authorization"] == "Bearer fixture-key"
        else:
            assert "authorization" not in item.headers
        assert item.content == json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        received.append(item)
        return httpx.Response(200, stream=Bytes(b'{"choices":[{"message":{"content":"{}"}}]}'))

    store = Store(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(store, client)
        old_current = runtime.current
        old = capture(runtime)
        lock = runtime.locks.session("binding-session")
        started = asyncio.Event()
        await lock.acquire()

        async def waiting() -> None:
            started.set()
            async with lock:
                output = await model(request(), binding=old)
                assert output.recovery.attempt_count == 1
                assert output.recovery.observation.turn_number == 0

        operation = asyncio.create_task(waiting())
        await started.wait()
        try:
            document = submission(runtime)
            if next_provider == "deepseek":
                document["active_provider"] = "deepseek"
                providers = document["providers"]
                assert isinstance(providers, dict)
                remote = providers["deepseek"]
                assert isinstance(remote, dict)
                remote["api_key"] = "fixture-key"
                remote["model"] = "next-model"
            changed = configure(ChangeInput(document), runtime=runtime)
            assert changed.effects.replacement is store.receipts[-1]
            assert changed.effects.replacement.durable
            assert runtime.current is not old_current
            assert runtime.current.registry is old_current.registry is old.registry
            current = capture(runtime)
            assert current.client is old.client is client
            assert current.sink is old.sink is runtime.sink
            assert current.lifetime is old.lifetime is runtime.lifetime
            assert runtime.store is store and runtime.locks.session("binding-session") is lock
            assert runtime.current.active.application.language == "English"
            assert (
                old_current.active.application.language
                == old.defaults.application.language
                == "Portuguese"
            )
            assert old.defaults.provider.settings.model == ""
            assert not operation.done() and received == []
        finally:
            lock.release()
            await operation
        async with lock:
            await model(request(), binding=current)
        assert len(received) == 2 and not client.is_closed
        assert isinstance(runtime.sink, Sink) and len(runtime.sink.records) == 6


async def test_prepare_preserves_exact_target_empty_fields_and_caller_records(
    tmp_path: Path,
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        binding = capture(runtime)
        # Valid segment: preparation does not admit the endpoint; the call child does.
        binding.defaults.provider.settings.api_base = ""
        initial = replace(request(), retries=2)
        pipe = ModelPipe.get(initial, binding=binding).prepare()
        prepared = pipe.container.call
        assert prepared is not None
        assert prepared.target.defaults is binding.defaults
        assert prepared.target.model == "" and prepared.target.api_base == ""
        assert prepared.target.thinking_enabled is False
        assert prepared.request is initial.request and prepared.observation is initial.observation
        assert prepared.retries == 2 and prepared.observation.turn_number == 0
        assert isinstance(runtime.sink, Sink) and runtime.sink.records == []


@pytest.mark.parametrize("ending", ["unavailable", "closed"])
async def test_model_and_config_reject_unavailable_resources_before_effects(
    tmp_path: Path, ending: Literal["unavailable", "closed"]
) -> None:
    store = Store(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(store, client)
        binding = capture(runtime)
        document = submission(runtime)
        old = runtime.current
        if ending == "closed":
            await client.aclose()
        else:
            runtime.lifetime.available = False
        with pytest.raises(RuntimeUnavailableError):
            await model(request(), binding=binding)
        with pytest.raises(ChangeError) as caught:
            configure(ChangeInput(document), runtime=runtime)
        assert caught.value.stage == "availability" and caught.value.effects is None
        assert not caught.value.published and isinstance(
            caught.value.__cause__, RuntimeUnavailableError
        )
        assert runtime.current is old and store.writes == 1
        assert isinstance(runtime.sink, Sink) and runtime.sink.records == []


async def test_capture_detaches_known_fields_and_secrets_without_changing_resources(
    tmp_path: Path,
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        document = encode_config(runtime.current.stored)
        document["active_provider"] = "deepseek"
        providers = document["providers"]
        assert isinstance(providers, dict)
        remote = providers["deepseek"]
        assert isinstance(remote, dict)
        remote["api_key"] = "fixture-key"
        remote["model"] = "secret-model"
        configure(ChangeInput(document), runtime=runtime)
        old = capture(runtime)
        source = runtime.current.active
        secret = SecretName("api_key")
        source.application.language = "mutated-owner"
        source.provider.settings.model = "mutated-owner-model"
        source.provider.secrets[secret].value = "mutated-owner-secret"
        assert old.defaults.application.language == "Portuguese"
        assert old.defaults.provider.settings.model == "secret-model"
        assert old.defaults.provider.secrets[secret].value == "fixture-key"
        old.defaults.application.language = "mutated-operation"
        old.defaults.provider.settings.model = "mutated-operation-model"
        old.defaults.provider.secrets[secret].value = "mutated-operation-secret"
        assert source.application.language == "mutated-owner"
        assert source.provider.settings.model == "mutated-owner-model"
        assert source.provider.secrets[secret].value == "mutated-owner-secret"
        assert runtime.current.stored.application.language == "Portuguese"
        stored_provider = runtime.current.stored.providers[source.provider.name]
        assert stored_provider.secrets[secret].value == "fixture-key"
        assert old.registry is runtime.current.registry and old.client is runtime.client
        assert old.lifetime is runtime.lifetime and old.sink is runtime.sink


@pytest.mark.parametrize("failure", ["before", "after", "unknown"])
async def test_persist_failures_preserve_known_receipts_without_memory_publication(
    tmp_path: Path, failure: Literal["before", "after", "unknown"]
) -> None:
    store = Store(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(store, client)
        old = runtime.current
        before = store.read_bytes("config.json")
        store.failure = failure
        with pytest.raises(ChangeError) as caught:
            configure(ChangeInput(submission(runtime)), runtime=runtime)
        error = caught.value
        assert error.stage == "persist" and not error.published
        assert isinstance(error.__cause__, UpdateError)
        assert error.effects is error.__cause__.effects and error.effects.creation is None
        if failure == "unknown":
            assert error.effects.replacement is None
        else:
            assert error.effects.replacement is store.receipts[-1]
            assert error.effects.replacement.status is (
                PublicationStatus.NOT_PUBLISHED
                if failure == "before"
                else PublicationStatus.DURABLE
            )
        assert (store.read_bytes("config.json") == before) is (failure == "before")
        assert runtime.current is old and old.active.provider.settings.model == ""
        assert store.writes == 2


async def test_invalid_submission_can_follow_durable_default_creation(tmp_path: Path) -> None:
    store = Store(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(store, client, persisted=False)
        old = runtime.current
        assert not store.path("config.json").exists()
        with pytest.raises(ChangeError) as caught:
            configure(ChangeInput({"language": None}), runtime=runtime)
        error = caught.value
        assert error.stage == "persist" and not error.published
        assert error.effects is not None and error.effects.creation is store.receipts[0]
        assert error.effects.creation.durable and error.effects.replacement is None
        assert runtime.current is old and store.writes == 1
        assert store.read_json("config.json") == encode_config(old.stored)


@pytest.mark.parametrize("failure", ["binding", "result", "unknown-result"])
async def test_post_persistence_failure_distinguishes_disk_memory_and_unknown_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: Literal["binding", "result", "unknown-result"],
) -> None:
    store = Store(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(store, client)
        old = runtime.current
        document = submission(runtime)
        if failure == "binding":

            def fail_binding(initial: Configuration) -> ActiveConfiguration:
                assert initial.providers[initial.active_provider].settings.model == "next-model"
                raise SyntheticError("binding")

            monkeypatch.setattr(changing, "select_active", fail_binding)
        elif failure == "result":
            materialize = ChangePipe.materialize

            def fail_result(pipe: ChangePipe) -> ChangeOutput:
                result = materialize(pipe)
                assert result.effects.replacement is store.receipts[-1]
                raise SyntheticError("result")

            monkeypatch.setattr(ChangePipe, "materialize", fail_result)
        else:

            def fail_unknown(
                initial: dict[str, JsonValue],
                *,
                store: FileStore,
                registry: Specifications,
                lock: RLock,
            ) -> Saved:
                persist_configuration(initial, store=store, registry=registry, lock=lock)
                raise SyntheticError("unknown-result")

            monkeypatch.setattr(changing, "persist_configuration", fail_unknown)
        with pytest.raises(ChangeError) as caught:
            configure(ChangeInput(document), runtime=runtime)
        error = caught.value
        assert isinstance(error.__cause__, SyntheticError)
        assert store.writes == 2 and store.read_json("config.json") == document
        assert error.published is (failure == "result")
        assert (runtime.current is old) is (failure != "result")
        if failure == "unknown-result":
            assert error.stage == "persist" and error.effects is None
        else:
            assert error.stage == failure
            assert error.effects is not None and error.effects.replacement is store.receipts[-1]
            assert error.effects.replacement.durable
        assert old.active.provider.settings.model == ""
        if failure == "result":
            assert capture(runtime).defaults.provider.settings.model == "next-model"


@pytest.mark.parametrize(
    "fault",
    ["saved", "effects", "binding", "receipt", "creation", "durability", "stored", "registry"],
)
async def test_publication_segment_rejects_missing_or_mismatched_evidence(
    tmp_path: Path,
    fault: Literal[
        "saved", "effects", "binding", "receipt", "creation", "durability", "stored", "registry"
    ],
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        old = runtime.current
        with runtime.config_lock:
            pipe = ChangePipe.get(ChangeInput(submission(runtime)), runtime=runtime)
            pipe.require_available().persist().prepare_binding()
            saved, binding = pipe.container.saved, pipe.container.binding
            assert saved is not None and binding is not None
            if fault == "saved":
                pipe.container.saved = None
            elif fault == "effects":
                pipe.container.effects = None
            elif fault == "binding":
                pipe.container.binding = None
            elif fault == "receipt":
                pipe.container.effects = Effects(saved.creation_receipt, replace(saved.receipt))
            elif fault == "creation":
                pipe.container.effects = Effects(saved.receipt, saved.receipt)
            elif fault == "durability":
                saved.receipt = replace(
                    saved.receipt, status=PublicationStatus.PUBLISHED_NOT_DURABLE
                )
                pipe.container.effects = Effects(saved.creation_receipt, saved.receipt)
            elif fault == "stored":
                pipe.container.binding = replace(binding, stored=old.stored)
            else:
                pipe.container.binding = replace(
                    binding, registry=Registry(binding.registry.entries)
                )
            with pytest.raises(RuntimeError, match="Runtime publication requires"):
                pipe.publish()
            assert pipe.container.stage == "publish" and not pipe.container.published
            assert runtime.current is old


def test_missing_pipeline_inputs_are_not_treated_as_ready_resources() -> None:
    pipe = ModelPipe()
    with pytest.raises(RuntimeError, match="input and captured binding"):
        pipe.prepare()
    pipe.container.input = request()
    with pytest.raises(RuntimeError, match="input and captured binding"):
        pipe.prepare()
    assert pipe.container.call is None
