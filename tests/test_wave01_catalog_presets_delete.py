"""Real deletion stages and run; only name/record children use typed fixtures."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.catalog.presets.contracts import PresetName, PresetRecord, RecordRead
from backend_logic.catalog.presets.delete.contracts import Input, Output
from backend_logic.catalog.presets.delete.pipeline import Pipe
from backend_logic.catalog.presets.delete.run import run
from backend_logic.catalog.presets.errors import PresetConflictError, PresetValidationError
from backend_logic.catalog.presets.name import run as naming
from backend_logic.catalog.presets.record.read import run as reading
from backend_logic.catalog.presets.record.read.contracts import Input as RecordInput
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.storage.paths import UnsafePathError


def record() -> PresetRecord:
    return PresetRecord(
        schema_version=1,
        preset_name=PresetName("shared-card"),
        character=CharacterDefinition(MindDefinition("Mara"), BodyDefinition("Mara")),
        avatar=None,
        revision=7,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        updated_at=datetime(2026, 2, 1, tzinfo=UTC),
    )


@dataclass
class Children:
    store: FileStore
    assets: FileStore
    locks: LockRegistry
    current: PresetRecord | None
    builtin: PresetRecord | None = None
    read_error: Exception | None = None
    calls: list[Literal["characters", "presets"]] = field(default_factory=list)
    named: asyncio.Event = field(default_factory=asyncio.Event)

    def name(self, initial: str, *, max_length: int) -> PresetName:
        assert initial == " shared-card "
        assert max_length == 64
        self.named.set()
        return PresetName("shared-card")

    def read(self, initial: RecordInput, *, store: FileStore) -> RecordRead:
        assert initial.name == "shared-card"
        assert self.locks.named("preset", initial.name).locked()
        self.calls.append(initial.directory)
        if self.read_error is not None:
            raise self.read_error
        if initial.directory == "characters":
            assert store is self.assets
            return RecordRead(self.builtin)
        assert store is self.store
        return RecordRead(self.current)


def prepare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Children:
    user = tmp_path / "user"
    assets = tmp_path / "assets"
    user.mkdir()
    assets.mkdir()
    children = Children(FileStore(user), FileStore(assets), LockRegistry(), record())
    monkeypatch.setattr(naming, "run", children.name)
    monkeypatch.setattr(reading, "run", children.read)
    return children


async def test_run_removes_only_named_user_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    children = prepare(tmp_path, monkeypatch)
    children.store.write_bytes("presets/shared-card.json", b"synthetic user record")
    children.store.write_bytes("presets/other-card.json", b"unrelated user record")
    children.assets.write_bytes("characters/other-card.json", b"immutable builtin")
    initial = Input(" shared-card ", 7)

    result = await run(initial, store=children.store, assets=children.assets, locks=children.locks)

    assert result == Output(PresetName("shared-card"), True)
    assert not children.store.path("presets/shared-card.json").exists()
    assert children.store.read_bytes("presets/other-card.json") == b"unrelated user record"
    assert children.assets.read_bytes("characters/other-card.json") == b"immutable builtin"
    assert children.calls == ["characters", "presets"]
    assert initial == Input(" shared-card ", 7)
    assert not children.locks.named("preset", "shared-card").locked()


async def test_absent_record_returns_false_without_creating_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    children = prepare(tmp_path, monkeypatch)
    children.current = None
    result = await run(
        Input(" shared-card ", 7),
        store=children.store,
        assets=children.assets,
        locks=children.locks,
    )
    assert result == Output(PresetName("shared-card"), False)
    assert not children.store.path("presets").exists()
    assert children.calls == ["characters", "presets"]


@pytest.mark.parametrize("conflict", ["builtin_character", "revision_conflict"])
async def test_conflicts_preserve_user_document(
    conflict: Literal["builtin_character", "revision_conflict"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    children = prepare(tmp_path, monkeypatch)
    children.store.write_bytes("presets/shared-card.json", b"unchanged")
    if conflict == "builtin_character":
        children.builtin = record()
    with pytest.raises(PresetConflictError) as caught:
        await run(
            Input(" shared-card ", 6),
            store=children.store,
            assets=children.assets,
            locks=children.locks,
        )
    assert caught.value.code == conflict
    assert str(caught.value) == (
        "Built-in character 'shared-card' cannot be deleted."
        if conflict == "builtin_character"
        else "This preset changed. Reload it before deleting."
    )
    assert children.calls == (
        ["characters"] if conflict == "builtin_character" else ["characters", "presets"]
    )
    assert children.store.read_bytes("presets/shared-card.json") == b"unchanged"
    assert not children.locks.named("preset", "shared-card").locked()


@pytest.mark.parametrize("expected_revision", [0, -1])
def test_nonpositive_revision_is_not_admitted(expected_revision: int) -> None:
    pipe = Pipe.get(Input("shared-card", expected_revision))
    pipe.container.current_read = RecordRead(record())
    with pytest.raises(ValueError, match="expected_revision must be positive"):
        pipe.admit_revision()
    assert pipe.container.revision_admitted is None
    assert pipe.container.removed is None


@pytest.mark.parametrize("corrupt", [False, True])
async def test_read_errors_propagate_before_removal(
    corrupt: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    children = prepare(tmp_path, monkeypatch)
    children.store.write_bytes("presets/shared-card.json", b"unchanged")
    error = (
        PresetValidationError("invalid_preset", "malformed builtin")
        if corrupt
        else PermissionError("synthetic read denial")
    )
    children.read_error = error
    with pytest.raises(type(error)) as caught:
        await run(
            Input(" shared-card ", 7),
            store=children.store,
            assets=children.assets,
            locks=children.locks,
        )
    assert caught.value is error
    assert children.calls == ["characters"]
    assert children.store.read_bytes("presets/shared-card.json") == b"unchanged"
    assert not children.locks.named("preset", "shared-card").locked()


def admitted_pipe() -> Pipe:
    pipe = Pipe.get(Input("shared-card", 7))
    pipe.container.name = PresetName("shared-card")
    pipe.container.builtin_read = RecordRead(None)
    pipe.reject_builtin()
    pipe.container.current_read = RecordRead(record())
    return pipe.admit_revision()


@pytest.mark.parametrize("failure", ["missing", "directory", "symlink"])
def test_unlink_failure_never_materializes_success(
    failure: Literal["missing", "directory", "symlink"], tmp_path: Path
) -> None:
    store = FileStore(tmp_path)
    (tmp_path / "presets").mkdir()
    target = store.path("presets/shared-card.json")
    expected_error: type[Exception]
    if failure == "directory":
        target.mkdir()
        expected_error = IsADirectoryError
    elif failure == "symlink":
        protected = tmp_path / "protected.json"
        protected.write_bytes(b"protected")
        target.symlink_to(protected)
        expected_error = UnsafePathError
    else:
        expected_error = FileNotFoundError
    pipe = admitted_pipe()
    with pytest.raises(expected_error):
        pipe.remove_document(store=store)
    assert pipe.container.removed is None
    with pytest.raises(RuntimeError, match="completed removal"):
        pipe.materialize()
    if failure == "symlink":
        assert (tmp_path / "protected.json").read_bytes() == b"protected"


def test_incomplete_stages_fail_without_fabricating_outcomes(tmp_path: Path) -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="completed builtin read"):
        pipe.reject_builtin()
    with pytest.raises(RuntimeError, match="absent current read"):
        pipe.mark_absent()
    with pytest.raises(RuntimeError, match="completed current read"):
        pipe.admit_revision()
    with pytest.raises(RuntimeError, match="deletion admission"):
        pipe.remove_document(store=FileStore(tmp_path))
    with pytest.raises(RuntimeError, match="completed removal"):
        pipe.materialize()
    assert pipe.container.builtin_absent is None
    assert pipe.container.revision_admitted is None
    assert pipe.container.removed is None

    pipe.container.input = Input("shared-card", 7)
    pipe.container.name = PresetName("shared-card")
    pipe.container.current_read = RecordRead(None)
    with pytest.raises(RuntimeError, match="requires current record"):
        pipe.admit_revision()
    pipe.mark_absent()
    assert pipe.materialize() == Output(PresetName("shared-card"), False)
    pipe.container.current_read = RecordRead(record())
    with pytest.raises(RuntimeError, match="absent current read"):
        pipe.mark_absent()


async def test_cancelled_lock_wait_never_reads_or_deletes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    children = prepare(tmp_path, monkeypatch)
    children.store.write_bytes("presets/shared-card.json", b"unchanged")
    lock = children.locks.named("preset", "shared-card")
    async with lock:
        task = asyncio.create_task(
            run(
                Input(" shared-card ", 7),
                store=children.store,
                assets=children.assets,
                locks=children.locks,
            )
        )
        await children.named.wait()
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert children.calls == []
        assert lock.locked()
    assert not lock.locked()
    assert children.store.read_bytes("presets/shared-card.json") == b"unchanged"
