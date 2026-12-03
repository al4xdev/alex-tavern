"""Production scenario deletion against isolated files, not simulated pipeline leaves."""

import asyncio
from pathlib import Path

import pytest

from backend_logic.catalog.scenarios.delete.contracts import Input, Output
from backend_logic.catalog.scenarios.delete.pipeline import Pipe
from backend_logic.catalog.scenarios.delete.run import run
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.storage.paths import UnsafePathError


async def test_delete_preserves_identity_and_other_resources(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    name = " Café, Moon.Garden "
    target = f"scenarios/{name}.json"
    store.write_bytes(target, b"not even JSON: deletion does not decode")
    untouched = (
        "scenarios/other.json",
        f"builtins/{name}.json",
        f"presets/{name}.json",
        f"sessions/{name}.json",
    )
    for relative in untouched:
        store.write_bytes(relative, b"preserved")
    initial = Input(name)
    locks = LockRegistry()

    assert await run(initial, store=store, locks=locks) == Output(name, True)
    assert initial == Input(name)
    assert not store.path(target).exists()
    for relative in untouched:
        assert store.read_bytes(relative) == b"preserved"
    assert await run(initial, store=store, locks=locks) == Output(name, False)
    assert not locks.named("scenario", name).locked()


async def test_missing_does_not_create_mutable_directory(tmp_path: Path) -> None:
    assert await run(Input("missing"), store=FileStore(tmp_path), locks=LockRegistry()) == Output(
        "missing", False
    )
    assert not (tmp_path / "scenarios").exists()


@pytest.mark.parametrize(
    "name",
    ["", " ", ".", "..", "../secret", "x/y", "x\\y", "/absolute", "x:y", "x\0y", "x\ny", "x\x7fy"],
)
async def test_invalid_name_fails_before_mutation(name: str, tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("secret.json", b"keep")
    with pytest.raises(UnsafePathError):
        await run(Input(name), store=store, locks=LockRegistry())
    assert store.read_bytes("secret.json") == b"keep"
    assert not (tmp_path / "scenarios").exists()


@pytest.mark.parametrize(
    ("directory", "suffix"),
    [("../presets", ".json"), ("/scenarios", ".json"), ("scenarios", "/../x"), ("scenarios", "\0")],
)
def test_explicit_path_handoff_cannot_escape(directory: str, suffix: str) -> None:
    pipe = Pipe.get(Input("garden"))
    with pytest.raises(UnsafePathError):
        pipe.validate_name().resolve_path(directory=directory, suffix=suffix)
    assert pipe.container.relative_path is None


async def test_directory_is_io_failure_not_missing(tmp_path: Path) -> None:
    target = tmp_path / "scenarios" / "garden.json"
    target.mkdir(parents=True)
    locks = LockRegistry()
    with pytest.raises(IsADirectoryError):
        await run(Input("garden"), store=FileStore(tmp_path), locks=locks)
    assert target.is_dir()
    assert not locks.named("scenario", "garden").locked()


@pytest.mark.parametrize("disappeared", [False, True])
def test_unlink_failure_preserves_uncompleted_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disappeared: bool
) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("scenarios/garden.json", b"keep")
    pipe = (
        Pipe.get(Input("garden"))
        .validate_name()
        .resolve_path(directory="scenarios", suffix=".json")
    )
    failure = (
        FileNotFoundError("disappeared after exists") if disappeared else PermissionError("denied")
    )
    attempts: list[Path] = []

    def fail_unlink(path: Path, missing_ok: bool = False) -> None:
        assert not missing_ok
        attempts.append(path)
        raise failure

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    with pytest.raises(OSError) as caught:
        pipe.remove_document(store=store)
    assert caught.value is failure
    assert attempts == [store.path("scenarios/garden.json")]
    assert pipe.container.removed is None
    with pytest.raises(RuntimeError, match="completed removal"):
        pipe.materialize()
    assert store.read_bytes("scenarios/garden.json") == b"keep"


async def test_symlink_is_rejected_without_touching_target(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("preserved.json", b"keep")
    (tmp_path / "scenarios").mkdir()
    link = tmp_path / "scenarios" / "garden.json"
    link.symlink_to(tmp_path / "preserved.json")
    with pytest.raises(UnsafePathError):
        await run(Input("garden"), store=store, locks=LockRegistry())
    assert link.is_symlink()
    assert store.read_bytes("preserved.json") == b"keep"


async def test_waiting_delete_cancels_without_removing_file(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("scenarios/garden.json", b"keep")
    locks = LockRegistry()
    lock = locks.named("scenario", "garden")
    started = asyncio.Event()

    async def delete() -> Output:
        started.set()
        return await run(Input("garden"), store=store, locks=locks)

    async with lock:
        task = asyncio.create_task(delete())
        try:
            # run has no suspension before acquiring the held named lock.
            await asyncio.wait_for(started.wait(), timeout=1)
            assert not task.done()
            assert store.read_bytes("scenarios/garden.json") == b"keep"
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    assert store.read_bytes("scenarios/garden.json") == b"keep"
    assert await run(Input("garden"), store=store, locks=locks) == Output("garden", True)


def test_unprepared_stages_fail_explicitly(tmp_path: Path) -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="input"):
        pipe.validate_name()
    with pytest.raises(RuntimeError, match="input"):
        pipe.resolve_path(directory="scenarios", suffix=".json")
    with pytest.raises(RuntimeError, match="resolved path"):
        pipe.remove_document(store=FileStore(tmp_path))
    with pytest.raises(RuntimeError, match="completed removal"):
        pipe.materialize()
    prepared = Pipe.get(Input("garden"))
    with pytest.raises(RuntimeError, match="completed removal"):
        prepared.materialize()
    prepared.container.removed = False
    assert prepared.materialize() == Output("garden", False)
    assert prepared.materialize() == Output("garden", False)
