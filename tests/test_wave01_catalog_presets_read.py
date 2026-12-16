"""Production preset-read pipeline; only naming and record-reader children are faked."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal

import pytest

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.catalog.presets.contracts import (
    AvatarReference,
    PresetName,
    PresetRecord,
    RecordRead,
    StoredAvatar,
)
from backend_logic.catalog.presets.name import run as naming
from backend_logic.catalog.presets.read.contracts import Input
from backend_logic.catalog.presets.read.pipeline import Pipe
from backend_logic.catalog.presets.read.run import run
from backend_logic.catalog.presets.record.read import run as reading
from backend_logic.catalog.presets.record.read.contracts import Input as RecordInput
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


def record(label: str, revision: int, *, with_avatar: bool = False) -> PresetRecord:
    # Container metadata fixture, not a claim of pixel decoding at this boundary.
    payload = b"\x00\x00\x00\x00\xff\x00\x00\xff\x00\x00"
    chunk = b"VP8X" + len(payload).to_bytes(4, "little") + payload
    data = b"RIFF" + (4 + len(chunk)).to_bytes(4, "little") + b"WEBP" + chunk
    avatar = StoredAvatar("image/webp", data, sha256(data).hexdigest(), len(data))
    return PresetRecord(
        schema_version=1,
        preset_name=PresetName("shared-card"),
        character=CharacterDefinition(
            MindDefinition(label, "Patient", [f"Private prior for {label}"], "Curious"),
            BodyDefinition(label, "Tall", "Blue coat"),
        ),
        avatar=avatar if with_avatar else None,
        revision=revision,
        created_at=datetime(2025, 2, 3, tzinfo=UTC),
        updated_at=datetime(2026, 4, 5, tzinfo=UTC),
    )


@dataclass
class Boundaries:
    user: PresetRecord | None | Exception
    builtin: PresetRecord | None | Exception
    store: FileStore
    assets: FileStore
    locks: LockRegistry = field(default_factory=LockRegistry)
    initial: Input = field(default_factory=lambda: Input("  shared-card  "))
    prepared: asyncio.Event = field(default_factory=asyncio.Event)
    reads: list[RecordInput] = field(default_factory=list)

    def name(self, initial: str, *, max_length: int) -> PresetName:
        assert initial == self.initial.name
        assert max_length == 64
        self.prepared.set()
        return PresetName("shared-card")

    def read(self, initial: RecordInput, *, store: FileStore) -> RecordRead:
        assert initial.name == "shared-card"
        assert self.locks.named("preset", initial.name).locked()
        self.reads.append(initial)
        if initial.directory == "presets":
            assert store is self.store
            value = self.user
        else:
            assert initial.directory == "characters"
            assert store is self.assets
            value = self.builtin
        if isinstance(value, Exception):
            raise value
        return RecordRead(value)


def prepare(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    user: PresetRecord | None | Exception,
    builtin: PresetRecord | None | Exception,
) -> Boundaries:
    mutable = tmp_path / "mutable"
    assets = tmp_path / "assets"
    mutable.mkdir()
    assets.mkdir()
    case = Boundaries(user, builtin, FileStore(mutable), FileStore(assets))
    monkeypatch.setattr(naming, "run", case.name)
    monkeypatch.setattr(reading, "run", case.read)
    return case


@pytest.mark.parametrize("source", ["user", "builtin"])
@pytest.mark.parametrize("with_avatar", [False, True])
async def test_run_projects_selected_record_without_aliasing_or_avatar_bytes(
    source: Literal["user", "builtin"],
    with_avatar: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = record("User", 7, with_avatar=with_avatar) if source == "user" else None
    builtin = record("Builtin", 2, with_avatar=True)
    if source == "builtin":
        builtin = record("Builtin", 2, with_avatar=with_avatar)
    selected = user if user is not None else builtin
    before = deepcopy(selected)
    case = prepare(tmp_path, monkeypatch, user, builtin)

    view = await run(case.initial, store=case.store, assets=case.assets, locks=case.locks)

    assert view.origin == source
    assert view.schema_version == selected.schema_version
    assert view.preset_name == selected.preset_name
    assert view.revision == selected.revision
    assert view.created_at == selected.created_at
    assert view.updated_at == selected.updated_at
    assert view.character == selected.character
    assert view.character is not selected.character
    if selected.avatar is None:
        assert view.avatar is None  # A user without an avatar never inherits the builtin's.
    else:
        assert view.avatar == AvatarReference(
            selected.preset_name,
            selected.revision,
            selected.avatar.media_type,
            selected.avatar.sha256,
            selected.avatar.size,
        )
    view.character.mind.name = "Edited owner copy"
    view.character.mind.knowledge.append("New owner prior")
    view.character.body.outfit = "Different coat"
    if view.avatar is not None:
        view.avatar.sha256 = "edited reference"
    assert selected == before
    assert case.initial.name == "  shared-card  "
    assert [item.directory for item in case.reads] == (
        ["presets"] if source == "user" else ["presets", "characters"]
    )
    assert not case.locks.named("preset", "shared-card").locked()
    assert list(case.store.root.iterdir()) == list(case.assets.root.iterdir()) == []


async def test_run_reports_absence_only_after_both_completed_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = prepare(tmp_path, monkeypatch, None, None)
    with pytest.raises(FileNotFoundError, match="Preset not found"):
        await run(case.initial, store=case.store, assets=case.assets, locks=case.locks)
    assert [item.directory for item in case.reads] == ["presets", "characters"]
    assert not case.locks.named("preset", "shared-card").locked()


@pytest.mark.parametrize("source", ["user", "builtin"])
@pytest.mark.parametrize("failure", ["corrupt", "unreadable"])
async def test_child_error_propagates_without_fallback_or_lock_leak(
    source: Literal["user", "builtin"],
    failure: Literal["corrupt", "unreadable"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = ValueError("corrupt record") if failure == "corrupt" else PermissionError("unreadable")
    case = prepare(
        tmp_path,
        monkeypatch,
        error if source == "user" else None,
        record("Builtin", 2) if source == "user" else error,
    )
    with pytest.raises(type(error)) as caught:
        await run(case.initial, store=case.store, assets=case.assets, locks=case.locks)
    assert caught.value is error
    assert [item.directory for item in case.reads] == (
        ["presets"] if source == "user" else ["presets", "characters"]
    )
    assert not case.locks.named("preset", "shared-card").locked()


def test_segment_requires_completed_reads_selection_and_projection() -> None:
    pipe = Pipe.get(Input("shared-card"))
    with pytest.raises(RuntimeError, match="completed user read"):
        pipe.select_source()
    pipe.container.user_read = RecordRead(None)
    with pytest.raises(RuntimeError, match="completed builtin read"):
        pipe.select_source()
    pipe.container.builtin_read = RecordRead(None)
    with pytest.raises(FileNotFoundError):
        pipe.select_source()
    assert pipe.container.selected is None
    with pytest.raises(RuntimeError, match="selected preset"):
        pipe.project_owner_view()
    with pytest.raises(RuntimeError, match="owner view"):
        pipe.materialize()


def test_valid_midpipeline_user_read_needs_no_builtin_lookup() -> None:
    pipe = Pipe()
    user = record("User", 11, with_avatar=True)
    pipe.container.user_read = RecordRead(user)
    assert pipe.select_source() is pipe
    assert pipe.container.selected is not None
    assert pipe.container.selected.record is user
    assert pipe.container.selected.origin == "user"
    assert pipe.container.builtin_read is None
    assert pipe.project_owner_view() is pipe
    assert pipe.materialize() is pipe.container.view
    assert pipe.materialize() is pipe.materialize()  # No repeated I/O at the terminal.
    assert Pipe().container.view is None


async def test_cancellation_waiting_for_normalized_lock_does_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = prepare(tmp_path, monkeypatch, record("User", 7), record("Builtin", 2))
    lock = case.locks.named("preset", "shared-card")
    async with lock:
        task = asyncio.create_task(
            run(case.initial, store=case.store, assets=case.assets, locks=case.locks)
        )
        try:
            await asyncio.wait_for(case.prepared.wait(), timeout=1)
            assert case.reads == []
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert lock.locked()
    assert case.reads == []
    assert not lock.locked()
