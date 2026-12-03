"""Production listing segments; identity-policy approval and whole-run parity are pending."""

from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.catalog.presets.contracts import (
    AvatarReference,
    Origin,
    PresetName,
    PresetRecord,
    PresetSummary,
    RecordRead,
    StoredAvatar,
)
from backend_logic.catalog.presets.list.contracts import Candidate
from backend_logic.catalog.presets.list.entry.contracts import Output
from backend_logic.catalog.presets.list.entry.pipeline import Pipe
from backend_logic.catalog.presets.record.read import run as reading
from backend_logic.catalog.presets.record.read.contracts import Input as RecordInput
from backend_logic.storage.files import FileStore


def record_fixture(*, with_avatar: bool) -> PresetRecord:
    # Structurally valid 256x256 VP8X fixture, not a claim about decoded pixels.
    payload = b"\x00\x00\x00\x00\xff\x00\x00\xff\x00\x00"
    chunk = b"VP8X" + len(payload).to_bytes(4, "little") + payload
    data = b"RIFF" + (4 + len(chunk)).to_bytes(4, "little") + b"WEBP" + chunk
    return PresetRecord(
        schema_version=1,
        preset_name=PresetName("mira"),
        character=CharacterDefinition(
            mind=MindDefinition(
                name="Míra",
                personality="Private character traits",
                knowledge=["Private prior"],
                current_mood="Private mood",
            ),
            body=BodyDefinition(name="Visible alias", physical_description="Physical sheet"),
        ),
        avatar=(
            StoredAvatar("image/webp", data, sha256(data).hexdigest(), len(data))
            if with_avatar
            else None
        ),
        revision=7,
        created_at=datetime(2025, 1, 1, tzinfo=UTC),
        updated_at=datetime(2026, 2, 3, 4, 5, tzinfo=UTC),
    )


def prepared_entry(origin: Origin) -> Pipe:
    """Valid canonical mid-pipeline fixture, after the unresolved identity stage."""
    pipe = Pipe.get(Candidate("mira", origin))
    pipe.container.name = PresetName("mira")
    pipe.container.source_identity_confirmed = True
    return pipe


@pytest.mark.parametrize("origin", ["builtin", "user"])
@pytest.mark.parametrize("with_avatar", [False, True])
def test_projection_keeps_summary_fields_without_private_record_or_image(
    origin: Origin, with_avatar: bool
) -> None:
    record = record_fixture(with_avatar=with_avatar)
    before = deepcopy(record)
    pipe = prepared_entry(origin)
    completed_read = RecordRead(record)
    pipe.container.record = completed_read

    assert pipe.project_summary() is pipe
    output = pipe.materialize()
    assert output.summary == PresetSummary(
        preset_name=record.preset_name,
        display_name="Míra",
        revision=7,
        updated_at=record.updated_at,
        avatar=(
            AvatarReference(
                preset_name=record.preset_name,
                revision=7,
                media_type=record.avatar.media_type,
                sha256=record.avatar.sha256,
                size=record.avatar.size,
            )
            if record.avatar is not None
            else None
        ),
        origin=origin,
    )
    assert record == before
    assert pipe.container.record is completed_read
    assert pipe.container.input == Candidate("mira", origin)
    assert pipe.container.name == PresetName("mira")
    assert pipe.container.source_identity_confirmed is True
    assert output.summary is not None
    assert not hasattr(output.summary, "character")
    if output.summary.avatar is not None:
        assert not hasattr(output.summary.avatar, "data")
        assert not hasattr(output.summary.avatar, "data_base64")
        output.summary.avatar.sha256 = "changed output metadata"
        assert record == before
    assert pipe.materialize() is output


@pytest.mark.parametrize("origin", ["builtin", "user"])
@pytest.mark.parametrize("absent", [False, True])
def test_source_specific_read_projects_once_without_other_source_fallback(
    origin: Origin, absent: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assets_root = tmp_path / "assets"
    assets_root.mkdir()
    store, assets = FileStore(tmp_path), FileStore(assets_root)
    pipe = prepared_entry(origin)
    record = None if absent else record_fixture(with_avatar=False)
    completed_read = RecordRead(record)
    calls: list[RecordInput] = []
    expected_store = assets if origin == "builtin" else store

    def read_child(initial: RecordInput, *, store: FileStore) -> RecordRead:
        assert store is expected_store
        assert initial == RecordInput(
            PresetName("mira"), "characters" if origin == "builtin" else "presets"
        )
        calls.append(initial)
        return completed_read

    monkeypatch.setattr(reading, "run", read_child)
    output = pipe.read_record(store=store, assets=assets).project_summary().materialize()
    assert len(calls) == 1
    assert pipe.container.record is completed_read
    if absent:
        assert output == Output(None)
    else:
        assert output.summary is not None
        assert output.summary.origin == origin
        assert output.summary.avatar is None
        assert output.summary.display_name == "Míra"
    assert pipe.materialize() is output
    assert len(calls) == 1


@pytest.mark.parametrize("origin", ["builtin", "user"])
def test_read_failure_propagates_without_partial_output_or_fallback(
    origin: Origin, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    pipe = prepared_entry(origin)
    failure = ValueError("invalid preset fixture")
    calls: list[RecordInput] = []

    def failing_child(initial: RecordInput, *, store: FileStore) -> RecordRead:
        calls.append(initial)
        raise failure

    monkeypatch.setattr(reading, "run", failing_child)
    with pytest.raises(ValueError) as caught:
        pipe.read_record(store=store, assets=store).project_summary().materialize()
    assert caught.value is failure
    assert len(calls) == 1
    assert pipe.container.record is None
    assert pipe.container.output is None
    with pytest.raises(RuntimeError, match="completed summary projection"):
        pipe.materialize()


def test_unexecuted_read_is_not_completed_absence() -> None:
    pipe = prepared_entry("user")
    with pytest.raises(RuntimeError, match="source and completed record read"):
        pipe.project_summary()
    assert pipe.container.output is None
    pipe.container.record = RecordRead(None)
    assert pipe.project_summary().materialize() == Output(None)


def test_projection_requires_source_even_for_completed_absence() -> None:
    pipe = Pipe()
    pipe.container.record = RecordRead(None)
    with pytest.raises(RuntimeError, match="source and completed record read"):
        pipe.project_summary()
    assert pipe.container.output is None


def test_read_rejects_unconfirmed_identity_before_calling_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pipe = Pipe.get(Candidate("mira", "user"))
    pipe.container.name = PresetName("mira")
    store = FileStore(tmp_path)

    def forbidden_child(initial: RecordInput, *, store: FileStore) -> RecordRead:
        raise AssertionError("unconfirmed entry reached record reader")

    monkeypatch.setattr(reading, "run", forbidden_child)
    with pytest.raises(RuntimeError, match="preserve its discovered file identity"):
        pipe.read_record(store=store, assets=store)
    assert pipe.container.record is None
    assert pipe.container.output is None
