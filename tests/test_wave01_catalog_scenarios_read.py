"""Exercise production reader leaves; replace only decoder/storage dependencies."""

import asyncio
import json
from pathlib import Path

import pytest

from backend_logic.catalog.scenarios.contracts import ScenarioDefinition, SceneDefinition
from backend_logic.catalog.scenarios.decode import run as decoding
from backend_logic.catalog.scenarios.decode.contracts import Input as DecodeInput
from backend_logic.catalog.scenarios.decode.contracts import Output as DecodeOutput
from backend_logic.catalog.scenarios.read.contracts import Input
from backend_logic.catalog.scenarios.read.pipeline import Pipe
from backend_logic.catalog.scenarios.read.run import run
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry
from backend_logic.storage.paths import UnsafePathError


@pytest.mark.parametrize("name", [" Café - 雨 ", "story.json", "STORY"])
async def test_run_reads_exact_identity_and_preserves_authoring_output(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    locks = LockRegistry()
    document: JsonValue = {
        "scene": {"location": f"Harbor of {name}"},
        "narrator_directives": "Private authoring instructions",
    }
    store.write_json(f"scenarios/{name}.json", document)
    initial = Input(name)
    expected = ScenarioDefinition(
        controlled_character_id="actor-a",
        scene=SceneDefinition(location=f"Harbor of {name}"),
        narrator_directives="Private authoring instructions",
    )
    received: list[DecodeInput] = []

    def decode(value: DecodeInput) -> DecodeOutput:
        assert locks.named("scenario", name).locked()
        assert value.document == document
        received.append(value)
        return DecodeOutput(expected)

    monkeypatch.setattr(decoding, "run", decode)
    result = await run(initial, store=store, locks=locks)

    assert result.definition is expected
    assert len(received) == 1
    assert initial.name == name
    assert store.read_json(f"scenarios/{name}.json") == document
    assert not locks.named("scenario", name).locked()


def test_name_validation_and_path_resolution_do_not_normalize() -> None:
    initial = Input(" Café .json ")
    pipe = Pipe.get(initial)
    assert pipe.validate_name() is pipe
    assert pipe.resolve_path(directory="scenarios", suffix=".json") is pipe
    assert pipe.container.input is initial
    assert pipe.container.relative_path == "scenarios/ Café .json .json"
    assert pipe.container.document is None


def test_invalid_names_are_rejected_before_a_path_is_prepared() -> None:
    for name in (
        "",
        " \t ",
        ".",
        "..",
        "../escape",
        "/absolute",
        "a/b",
        "a\\b",
        "a:b",
        "x\0",
        "x\n",
        "x\x7f",
    ):
        pipe = Pipe.get(Input(name))
        with pytest.raises(UnsafePathError):
            pipe.validate_name()
        assert pipe.container.relative_path is None
        assert pipe.container.document is None


def test_explicit_path_arguments_cannot_escape_the_storage_root() -> None:
    for directory, suffix in (
        ("../scenarios", ".json"),
        ("/scenarios", ".json"),
        ("scenarios//nested", ".json"),
        ("scenarios", "/../other.json"),
        ("scenarios", "\\other.json"),
    ):
        pipe = Pipe.get(Input("story")).validate_name()
        with pytest.raises(UnsafePathError):
            pipe.resolve_path(directory=directory, suffix=suffix)
        assert pipe.container.relative_path is None


def test_missing_stages_fail_explicitly(tmp_path: Path) -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="validate_name requires input"):
        pipe.validate_name()
    with pytest.raises(RuntimeError, match="resolve_path requires input"):
        pipe.resolve_path(directory="scenarios", suffix=".json")
    with pytest.raises(RuntimeError, match="read_document requires a resolved path"):
        pipe.read_document(store=FileStore(tmp_path))
    with pytest.raises(RuntimeError, match="decode_definition requires a read document"):
        pipe.decode_definition()
    with pytest.raises(RuntimeError, match="materialize requires a decoded definition"):
        pipe.materialize()


async def test_null_and_empty_object_are_read_not_synthesized(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    locks = LockRegistry()
    documents: list[JsonValue] = [None, {}, [], "text", 0, False]
    for index, document in enumerate(documents):
        name = f"raw-{index}"
        store.write_json(f"scenarios/{name}.json", document)
        pipe = (
            Pipe.get(Input(name))
            .validate_name()
            .resolve_path(directory="scenarios", suffix=".json")
        )
        async with locks.named("scenario", name):
            assert pipe.read_document(store=store) is pipe
        assert pipe.container.document == DecodeInput(document)
        assert pipe.container.definition is None


async def test_decode_failure_propagates_and_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    store.write_json("scenarios/null.json", None)
    locks = LockRegistry()
    failure = ValueError("decoder rejects null")
    received: list[DecodeInput] = []

    def decode(value: DecodeInput) -> DecodeOutput:
        assert value.document is None
        assert locks.named("scenario", "null").locked()
        received.append(value)
        raise failure

    monkeypatch.setattr(decoding, "run", decode)
    with pytest.raises(ValueError, match="decoder rejects null") as caught:
        await run(Input("null"), store=store, locks=locks)
    assert caught.value is failure
    assert len(received) == 1
    assert not locks.named("scenario", "null").locked()


async def test_missing_or_corrupt_file_does_not_decode_or_create_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    locks = LockRegistry()

    def decode(value: DecodeInput) -> DecodeOutput:
        raise AssertionError("reader must not manufacture decoder input after I/O failure")

    monkeypatch.setattr(decoding, "run", decode)
    with pytest.raises(FileNotFoundError):
        await run(Input("missing"), store=store, locks=locks)
    assert not (tmp_path / "scenarios").exists()
    assert not locks.named("scenario", "missing").locked()

    store.write_bytes("scenarios/corrupt.json", b'{"scene":')
    with pytest.raises(json.JSONDecodeError):
        await run(Input("corrupt"), store=store, locks=locks)
    assert store.read_bytes("scenarios/corrupt.json") == b'{"scene":'
    assert not locks.named("scenario", "corrupt").locked()


async def test_storage_failure_is_not_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    locks = LockRegistry()
    calls: list[str] = []
    failure = PermissionError("synthetic unreadable scenario")

    def read_json(relative: str) -> JsonValue:
        assert locks.named("scenario", "private").locked()
        calls.append(relative)
        raise failure

    monkeypatch.setattr(store, "read_json", read_json)
    with pytest.raises(PermissionError) as caught:
        await run(Input("private"), store=store, locks=locks)
    assert caught.value is failure
    assert calls == ["scenarios/private.json"]
    assert not locks.named("scenario", "private").locked()


class ObservedLocks(LockRegistry):
    def __init__(self) -> None:
        super().__init__()
        self.requested = asyncio.Event()

    def named(self, namespace: str, name: str) -> asyncio.Lock:
        lock = super().named(namespace, name)
        self.requested.set()
        return lock


async def test_cancellation_waiting_for_named_lock_performs_no_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    locks = ObservedLocks()
    calls: list[str] = []

    def read_json(relative: str) -> JsonValue:
        calls.append(relative)
        raise AssertionError("cancelled waiting reader must not access the store")

    monkeypatch.setattr(store, "read_json", read_json)
    lock = locks.named("scenario", "held")
    async with lock:
        locks.requested.clear()
        task = asyncio.create_task(run(Input("held"), store=store, locks=locks))
        try:
            await asyncio.wait_for(locks.requested.wait(), timeout=1)
            assert not task.done()
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert lock.locked()
    assert not lock.locked()
    assert calls == []
