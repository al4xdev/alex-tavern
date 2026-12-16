"""Real avatar selection/output with typed child seams and synthetic admitted records."""

import hashlib
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.catalog.presets.avatar.contracts import Input
from backend_logic.catalog.presets.avatar.pipeline import Pipe
from backend_logic.catalog.presets.avatar.run import run
from backend_logic.catalog.presets.contracts import (
    PresetName,
    PresetRecord,
    RecordRead,
    StoredAvatar,
)
from backend_logic.catalog.presets.name import run as naming_module
from backend_logic.catalog.presets.record.read import run as reading_module
from backend_logic.catalog.presets.record.read.contracts import Input as RecordInput
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


def record(*, with_avatar: bool, revision: int) -> PresetRecord:
    # Source tests use this VP8X header fixture for admission, not pixel decoding.
    payload = b"\0\0\0\0" + (255).to_bytes(3, "little") * 2
    data = b"RIFF" + (22).to_bytes(4, "little") + b"WEBPVP8X" + (10).to_bytes(4, "little") + payload
    avatar = StoredAvatar("image/webp", data, hashlib.sha256(data).hexdigest(), len(data))
    return PresetRecord(
        schema_version=1,
        preset_name=PresetName("shared-card"),
        character=CharacterDefinition(
            MindDefinition("Ada", "private personality", ["private prior"], "curious"),
            BodyDefinition("Ada", "tall", "coat"),
        ),
        avatar=avatar if with_avatar else None,
        revision=revision,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        updated_at=datetime(2026, 1, revision, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    "outcome",
    ["user_avatar", "user_without_avatar", "builtin_avatar", "builtin_without_avatar", "missing"],
)
async def test_run_selects_record_before_avatar_availability(
    outcome: Literal[
        "user_avatar", "user_without_avatar", "builtin_avatar", "builtin_without_avatar", "missing"
    ],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = (
        record(with_avatar=outcome == "user_avatar", revision=7)
        if outcome in {"user_avatar", "user_without_avatar"}
        else None
    )
    builtin = (
        None
        if outcome == "missing"
        else record(with_avatar=outcome != "builtin_without_avatar", revision=1)
    )
    before_user, before_builtin = deepcopy(user), deepcopy(builtin)
    store, assets = FileStore(tmp_path), FileStore(tmp_path)
    locks = LockRegistry()
    inputs: list[RecordInput] = []

    def naming(value: str, *, max_length: int) -> PresetName:
        assert value == " shared-card " and max_length == 64
        return PresetName("shared-card")

    def reading(initial: RecordInput, *, store: FileStore) -> RecordRead:
        assert locks.named("preset", "shared-card").locked()
        assert initial.name == "shared-card"
        inputs.append(initial)
        if initial.directory == "presets":
            assert store is user_store
            return RecordRead(user)
        assert store is assets
        return RecordRead(builtin)

    user_store = store
    monkeypatch.setattr(naming_module, "run", naming)
    monkeypatch.setattr(reading_module, "run", reading)
    if outcome in {"user_avatar", "builtin_avatar"}:
        result = await run(Input(" shared-card "), store=store, assets=assets, locks=locks)
        selected = user if user is not None else builtin
        assert selected is not None and selected.avatar is not None
        assert result == selected.avatar
        assert result is not selected.avatar
        assert result.size == len(result.data)
        assert result.sha256 == hashlib.sha256(result.data).hexdigest()
        result.sha256 = "changed by caller"
        assert selected.avatar.sha256 == hashlib.sha256(selected.avatar.data).hexdigest()
    else:
        with pytest.raises(FileNotFoundError, match="Preset avatar not found"):
            await run(Input(" shared-card "), store=store, assets=assets, locks=locks)
    assert [value.directory for value in inputs] == (
        ["presets"] if user is not None else ["presets", "characters"]
    )
    assert user == before_user and builtin == before_builtin
    assert not locks.named("preset", "shared-card").locked()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("directory", ["presets", "characters"])
@pytest.mark.parametrize("error_type", [ValueError, OSError])
async def test_child_failure_propagates_without_fallback_or_output(
    directory: Literal["presets", "characters"],
    error_type: type[Exception],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FileStore(tmp_path)
    locks = LockRegistry()
    calls: list[str] = []
    failure = error_type("synthetic source failure")

    def naming(value: str, *, max_length: int) -> PresetName:
        assert value == "shared-card" and max_length == 64
        return PresetName(value)

    def reading(initial: RecordInput, *, store: FileStore) -> RecordRead:
        assert store.root == tmp_path
        assert locks.named("preset", initial.name).locked()
        calls.append(initial.directory)
        if initial.directory == directory:
            raise failure
        return RecordRead(None)

    monkeypatch.setattr(naming_module, "run", naming)
    monkeypatch.setattr(reading_module, "run", reading)
    with pytest.raises(error_type) as caught:
        await run(Input("shared-card"), store=store, assets=store, locks=locks)
    assert caught.value is failure
    assert calls == (["presets"] if directory == "presets" else ["presets", "characters"])
    assert not locks.named("preset", "shared-card").locked()


def test_incomplete_selection_cannot_be_materialized() -> None:
    pipe = Pipe.get(Input("shared-card"))
    with pytest.raises(RuntimeError, match="completed user read"):
        pipe.select_avatar()
    pipe.container.user_read = RecordRead(None)
    with pytest.raises(RuntimeError, match="completed builtin read"):
        pipe.select_avatar()
    with pytest.raises(RuntimeError, match="selected image"):
        pipe.materialize()
    pipe.container.builtin_read = RecordRead(None)
    with pytest.raises(FileNotFoundError):
        pipe.select_avatar()
    assert pipe.container.avatar is None


def test_selection_preserves_inputs_and_materialize_has_no_further_effects() -> None:
    initial = Input("shared-card")
    user = record(with_avatar=True, revision=7)
    pipe = Pipe.get(initial)
    pipe.container.name = user.preset_name
    pipe.container.user_read = RecordRead(user)
    before = deepcopy(pipe.container)
    assert pipe.select_avatar() is pipe
    result = pipe.materialize()
    assert pipe.materialize() is result
    assert pipe.container.input is initial
    assert pipe.container.user_read == before.user_read
    assert pipe.container.builtin_read is None
    assert pipe.container.name == before.name
    assert result == user.avatar
