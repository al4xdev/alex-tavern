"""Production save behavior; only the child encoder and storage failures are synthetic."""

import asyncio
from copy import deepcopy
from pathlib import Path

import pytest

from backend_logic.catalog.scenarios.contracts import ScenarioDefinition
from backend_logic.catalog.scenarios.save.contracts import Input, Output
from backend_logic.catalog.scenarios.save.encode import run as encoding
from backend_logic.catalog.scenarios.save.encode.contracts import Output as Encoded
from backend_logic.catalog.scenarios.save.pipeline import Pipe
from backend_logic.catalog.scenarios.save.run import run
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)
from backend_logic.storage.locks import LockRegistry
from backend_logic.storage.paths import UnsafePathError


class ObservedStore(FileStore):
    """Observe the publication boundary without replacing the save implementation."""

    def __init__(self, root: Path, lock: asyncio.Lock) -> None:
        super().__init__(root)
        self.lock = lock
        self.calls: list[tuple[str, JsonValue]] = []
        self.failure: AtomicWriteError | None = None

    def write_json(self, relative: str, value: JsonValue) -> WriteReceipt:
        assert self.lock.locked()
        self.calls.append((relative, deepcopy(value)))
        if self.failure is not None:
            raise self.failure
        return super().write_json(relative, value)


def install_encoder(
    monkeypatch: pytest.MonkeyPatch,
    initial: Input,
    document: dict[str, JsonValue],
    entered: asyncio.Event | None = None,
) -> None:
    def encode(definition: ScenarioDefinition) -> Encoded:
        assert definition is initial.definition
        if entered is not None:
            entered.set()
        return Encoded(deepcopy(document))

    monkeypatch.setattr(encoding, "run", encode)


@pytest.mark.parametrize("name", ["café à noite", "  Alice's Adventure!  ", "Mixed.Case.json"])
async def test_run_publishes_and_replaces_exact_name_under_named_lock(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    initial = Input(name, ScenarioDefinition(character_preset_ids={"a": "preset-A"}))
    before = deepcopy(initial)
    document: dict[str, JsonValue] = {
        "character_preset_ids": {"a": "preset-A"},
        "narrator_directives": "A quiet evening.",
    }
    install_encoder(monkeypatch, initial, document)
    locks = LockRegistry()
    lock = locks.named("scenario", name)
    store = ObservedStore(tmp_path, lock)
    relative = f"scenarios/{name}.json"

    result = await run(initial, store=store, locks=locks)

    assert result == Output(name, PublicationStatus.DURABLE)
    assert store.read_json(relative) == document
    assert store.calls == [(relative, document)]
    assert initial == before
    assert not lock.locked()

    document["narrator_directives"] = "An altered evening."
    result = await run(initial, store=store, locks=locks)

    assert result == Output(name, PublicationStatus.DURABLE)
    assert store.read_json(relative) == document
    assert len(store.calls) == 2
    assert initial == before
    assert not lock.locked()


@pytest.mark.parametrize(
    "name",
    ["", " ", ".", "..", "../escape", "/absolute", "a/b", "a\\b", "a:b", "a\0b", "a\nb", "a\x7fb"],
)
async def test_invalid_name_rejected_before_encoder_or_filesystem(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_encoder(definition: ScenarioDefinition) -> Encoded:
        raise AssertionError("Invalid name reached encoder")

    monkeypatch.setattr(encoding, "run", unexpected_encoder)
    with pytest.raises(UnsafePathError, match="filename component"):
        await run(
            Input(name, ScenarioDefinition()), store=FileStore(tmp_path), locks=LockRegistry()
        )
    assert not (tmp_path / "scenarios").exists()


@pytest.mark.parametrize("preset", ["same-preset", ""])
async def test_duplicate_preset_ids_rejected_before_encoding_or_publication(
    preset: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_encoder(definition: ScenarioDefinition) -> Encoded:
        raise AssertionError("Duplicate preset reached encoder")

    monkeypatch.setattr(encoding, "run", unexpected_encoder)
    initial = Input(
        "duplicate", ScenarioDefinition(character_preset_ids={"a": preset, "b": preset})
    )
    before = deepcopy(initial)
    with pytest.raises(ValueError, match="cannot link the same character preset twice"):
        await run(initial, store=FileStore(tmp_path), locks=LockRegistry())
    assert initial == before
    assert not (tmp_path / "scenarios").exists()


def test_preset_links_preserve_exact_identity_and_allow_empty_mapping() -> None:
    for links in ({}, {"a": "Preset", "b": "preset", "c": " preset "}):
        initial = Input("distinct", ScenarioDefinition(character_preset_ids=links))
        pipe = Pipe.get(initial)
        assert pipe.validate_preset_links() is pipe
        assert pipe.container.input is initial


@pytest.mark.parametrize("status", list(PublicationStatus))
async def test_commit_retains_failure_receipt_without_retry(
    status: PublicationStatus, tmp_path: Path
) -> None:
    locks = LockRegistry()
    lock = locks.named("scenario", "failure")
    store = ObservedStore(tmp_path, lock)
    receipt = WriteReceipt(tmp_path / "scenarios/failure.json", status, 12)
    error = AtomicWriteError(receipt, "synthetic_storage_boundary")
    store.failure = error
    pipe = Pipe.get(Input("failure", ScenarioDefinition()))
    pipe.validate_name().validate_preset_links().resolve_path(directory="scenarios", suffix=".json")
    # This is the valid state immediately after the child encoder returns.
    pipe.container.document = {"character_preset_ids": {}}

    async with lock:
        with pytest.raises(AtomicWriteError) as caught:
            pipe.commit(store=store)

    assert caught.value is error
    assert pipe.container.receipt is receipt
    assert len(store.calls) == 1
    assert not lock.locked()
    assert not (tmp_path / "scenarios").exists()


async def test_run_propagates_publication_failure_and_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    initial = Input("failure", ScenarioDefinition())
    install_encoder(monkeypatch, initial, {})
    locks = LockRegistry()
    lock = locks.named("scenario", initial.name)
    store = ObservedStore(tmp_path, lock)
    error = AtomicWriteError(
        WriteReceipt(
            tmp_path / "scenarios/failure.json", PublicationStatus.PUBLISHED_NOT_DURABLE, 3
        ),
        "synthetic_directory_fsync",
    )
    store.failure = error

    with pytest.raises(AtomicWriteError) as caught:
        await run(initial, store=store, locks=locks)

    assert caught.value is error
    assert len(store.calls) == 1
    assert not lock.locked()


async def test_encoder_failure_has_no_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = ValueError("synthetic child rejection")

    def reject(definition: ScenarioDefinition) -> Encoded:
        raise error

    monkeypatch.setattr(encoding, "run", reject)
    locks = LockRegistry()
    lock = locks.named("scenario", "invalid")
    store = ObservedStore(tmp_path, lock)
    with pytest.raises(ValueError) as caught:
        await run(Input("invalid", ScenarioDefinition()), store=store, locks=locks)
    assert caught.value is error
    assert store.calls == []
    assert not lock.locked()


async def test_waiting_save_cancellation_does_not_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    initial = Input("waiting", ScenarioDefinition())
    entered = asyncio.Event()
    install_encoder(monkeypatch, initial, {}, entered)
    locks = LockRegistry()
    lock = locks.named("scenario", initial.name)
    store = ObservedStore(tmp_path, lock)

    async with lock:
        task = asyncio.create_task(run(initial, store=store, locks=locks))
        try:
            await entered.wait()
            assert store.calls == []
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert lock.locked()
    assert store.calls == []
    assert not (tmp_path / "scenarios").exists()


def test_required_state_is_not_replaced_with_defaults(tmp_path: Path) -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="validate_name requires input"):
        pipe.validate_name()
    with pytest.raises(RuntimeError, match="validate_preset_links requires input"):
        pipe.validate_preset_links()
    with pytest.raises(RuntimeError, match="resolve_path requires input"):
        pipe.resolve_path(directory="scenarios", suffix=".json")
    with pytest.raises(RuntimeError, match="encode_definition requires input"):
        pipe.encode_definition()
    with pytest.raises(RuntimeError, match="commit requires path and document"):
        pipe.commit(store=FileStore(tmp_path))
    with pytest.raises(RuntimeError, match="materialize requires input and receipt"):
        pipe.materialize()

    pipe.container.input = Input("empty", ScenarioDefinition())
    with pytest.raises(RuntimeError, match="materialize requires input and receipt"):
        pipe.materialize()
    pipe.resolve_path(directory="scenarios", suffix=".json")
    with pytest.raises(RuntimeError, match="commit requires path and document"):
        pipe.commit(store=FileStore(tmp_path))


@pytest.mark.parametrize("status", list(PublicationStatus))
def test_materialize_preserves_receipt_status_without_filesystem_paths(
    status: PublicationStatus, tmp_path: Path
) -> None:
    pipe = Pipe.get(Input("status", ScenarioDefinition()))
    receipt = WriteReceipt(tmp_path / "scenarios/status.json", status, None)
    pipe.container.receipt = receipt
    assert pipe.materialize() == Output("status", status)
    assert pipe.materialize() == Output("status", status)
    assert pipe.container.receipt is receipt
