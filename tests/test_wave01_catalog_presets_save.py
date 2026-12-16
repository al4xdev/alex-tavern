"""Production save behavior with typed child boundaries and isolated storage."""

import hashlib
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.catalog.presets.contracts import (
    AvatarDefinition,
    PresetName,
    PresetRecord,
    RecordRead,
    StoredAvatar,
)
from backend_logic.catalog.presets.errors import PresetConflictError, PresetValidationError
from backend_logic.catalog.presets.name import run as naming
from backend_logic.catalog.presets.record.read import run as reading
from backend_logic.catalog.presets.record.read.contracts import Input as RecordInput
from backend_logic.catalog.presets.save.contracts import Input
from backend_logic.catalog.presets.save.encode import run as encoding
from backend_logic.catalog.presets.save.pipeline import Pipe
from backend_logic.catalog.presets.save.run import run
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)
from backend_logic.storage.locks import LockRegistry


@dataclass
class FixedClock:
    instant: datetime
    calls: int = 0

    def now(self) -> datetime:
        self.calls += 1
        return self.instant


def character() -> CharacterDefinition:
    return CharacterDefinition(
        MindDefinition("  Mira  ", "Careful", ["Private recollection"], "Curious"),
        BodyDefinition("Mira's body", "Tall", "Blue coat"),
    )


def avatar() -> StoredAvatar:
    # Source admission inspects RIFF/container dimensions, not decoded image pixels.
    payload = b"\x00" * 4 + (255).to_bytes(3, "little") * 2
    chunk = b"VP8X" + len(payload).to_bytes(4, "little") + payload
    data = b"RIFF" + (len(chunk) + 4).to_bytes(4, "little") + b"WEBP" + chunk
    return StoredAvatar("image/webp", data, hashlib.sha256(data).hexdigest(), len(data))


def current_record() -> PresetRecord:
    return PresetRecord(
        1,
        PresetName("mira"),
        character(),
        None,
        4,
        datetime(2025, 1, 1, tzinfo=UTC),
        datetime(2025, 2, 1, tzinfo=UTC),
    )


def candidate(*, current: PresetRecord | None = None) -> Pipe:
    pipe = Pipe.get(Input("mira", character(), None, None, False))
    pipe.container.name = PresetName("mira")
    pipe.admit_character()
    pipe.container.builtin_read = RecordRead(None)
    pipe.reject_builtin()
    pipe.container.current_read = RecordRead(current)
    pipe.retain_avatar()
    return pipe


def prepared() -> Pipe:
    pipe = candidate()
    pipe.read_time(clock=FixedClock(datetime(2025, 3, 1, tzinfo=UTC)))
    pipe.admit_write(initial_revision=1).prepare_record(schema_version=1)
    pipe.prepare_owner_view().resolve_path(directory="presets", suffix=".json")
    return pipe


def test_character_is_detached_without_coercion_or_text_normalization() -> None:
    initial = Input("mira", character(), None, None, False)
    original = deepcopy(initial.character)
    pipe = Pipe.get(initial).admit_character()
    admitted = pipe.container.character
    assert admitted == original
    assert admitted is not initial.character
    assert admitted is not None
    admitted.mind.knowledge.append("New private recollection")
    admitted.body.outfit = "Red coat"
    assert initial.character == original


@pytest.mark.parametrize("mind_blank", [True, False])
def test_blank_authored_names_are_rejected(mind_blank: bool) -> None:
    initial = Input("mira", character(), None, None, False)
    if mind_blank:
        initial.character.mind.name = " \t"
    else:
        initial.character.body.name = "\n"
    pipe = Pipe.get(initial)
    with pytest.raises(PresetValidationError) as caught:
        pipe.admit_character()
    assert caught.value.code == "invalid_character"
    assert pipe.container.character is None


def test_builtin_protection_requires_completed_absence() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="completed lookup"):
        pipe.reject_builtin()
    pipe.container.builtin_read = RecordRead(current_record())
    with pytest.raises(PresetConflictError) as caught:
        pipe.reject_builtin()
    assert caught.value.code == "builtin_character"
    assert pipe.container.builtin_absent is None


def test_avatar_retention_is_detached_and_omission_is_not_deletion() -> None:
    current = current_record()
    current.avatar = avatar()
    pipe = candidate(current=current)
    assert pipe.container.avatar is not None
    retained = pipe.container.avatar.value
    assert retained == current.avatar
    assert retained is not current.avatar
    assert retained is not None
    retained.sha256 = "changed"
    assert current.avatar == avatar()
    assert pipe.container.input is not None
    pipe.container.input.avatar = AvatarDefinition("image/webp", "submitted")
    with pytest.raises(RuntimeError, match="omitted avatar"):
        pipe.retain_avatar()


@pytest.mark.parametrize(
    "instant",
    [datetime(2025, 3, 1), datetime(2025, 3, 1, tzinfo=timezone(timedelta(hours=1)))],
)
def test_invalid_clock_does_not_admit_timestamp(instant: datetime) -> None:
    pipe = candidate()
    clock = FixedClock(instant)
    with pytest.raises(ValueError, match="aware UTC"):
        pipe.read_time(clock=clock)
    assert clock.calls == 1
    assert pipe.container.timestamp is None


@pytest.mark.parametrize(
    ("exists", "replace", "expected", "code"),
    [
        (True, False, 4, "replace_confirmation_required"),
        (True, True, None, "revision_conflict"),
        (True, True, 3, "revision_conflict"),
        (True, True, 0, "revision_conflict"),
        (False, True, None, "preset_missing"),
        (False, False, 4, "preset_missing"),
    ],
)
def test_revision_conflicts_leave_candidate_unadmitted(
    exists: bool, replace: bool, expected: int | None, code: str
) -> None:
    pipe = candidate(current=current_record() if exists else None)
    assert pipe.container.input is not None
    pipe.container.input.replace = replace
    pipe.container.input.expected_revision = expected
    pipe.read_time(clock=FixedClock(datetime(2025, 3, 1, tzinfo=UTC)))
    with pytest.raises(PresetConflictError) as caught:
        pipe.admit_write(initial_revision=1)
    assert caught.value.code == code
    assert pipe.container.revision is None
    assert pipe.container.created_at is None
    assert pipe.container.record is None


def test_owner_projection_detaches_private_authoring_and_references_avatar() -> None:
    pipe = prepared()
    record = pipe.container.record
    assert record is not None
    record.avatar = avatar()
    pipe.prepare_owner_view()
    view = pipe.container.view
    assert view is not None
    assert view.origin == "user"
    assert view.avatar is not None
    assert view.avatar.preset_name == record.preset_name
    assert view.avatar.revision == 1
    assert view.avatar.sha256 == avatar().sha256
    assert view.character.mind.knowledge == ["Private recollection"]
    view.character.mind.knowledge.clear()
    assert record.character.mind.knowledge == ["Private recollection"]
    assert record.avatar == avatar()


@pytest.mark.parametrize("directory", ["characters", "../presets", "/presets"])
def test_path_cannot_redirect_publication(directory: str) -> None:
    pipe = candidate()
    with pytest.raises(ValueError, match="user presets"):
        pipe.resolve_path(directory=directory, suffix=".json")
    assert pipe.container.relative_path is None


class FailedStore(FileStore):
    def __init__(self, root: Path, status: PublicationStatus) -> None:
        super().__init__(root)
        self.error = AtomicWriteError(WriteReceipt(root / "presets/mira.json", status, 5), "test")
        self.calls = 0

    def write_json(self, relative: str, value: JsonValue) -> WriteReceipt:
        self.calls += 1
        assert relative == "presets/mira.json"
        assert value == {"schema_version": 1}
        raise self.error


@pytest.mark.parametrize("status", list(PublicationStatus))
def test_atomic_failure_retains_exact_error_and_never_retries(
    tmp_path: Path, status: PublicationStatus
) -> None:
    pipe = prepared()
    pipe.container.document = {"schema_version": 1}
    store = FailedStore(tmp_path, status)
    with pytest.raises(AtomicWriteError) as caught:
        pipe.commit(store=store)
    assert caught.value is store.error
    assert pipe.container.receipt is store.error.receipt
    with pytest.raises(RuntimeError, match="already attempted"):
        pipe.commit(store=store)
    assert store.calls == 1
    if status is not PublicationStatus.DURABLE:
        with pytest.raises(RuntimeError, match="durable publication"):
            pipe.materialize()


def test_required_stages_do_not_materialize_or_publish(tmp_path: Path) -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    with pytest.raises(RuntimeError):
        pipe.prepare_record(schema_version=1)
    with pytest.raises(RuntimeError):
        pipe.prepare_owner_view()
    with pytest.raises(RuntimeError):
        pipe.commit(store=FileStore(tmp_path))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("replace", [False, True])
async def test_real_save_run_publishes_under_named_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replace: bool
) -> None:
    locks = LockRegistry()
    lock = locks.named("preset", "mira")
    current = current_record() if replace else None
    now = datetime(2025, 3, 1, tzinfo=UTC)
    expected = PresetRecord(
        1,
        PresetName("mira"),
        character(),
        None,
        5 if replace else 1,
        current.created_at if current is not None else now,
        now,
    )
    document: dict[str, JsonValue] = {
        "schema_version": 1,
        "preset_name": "mira",
        "character": {
            "mind": {
                "name": "  Mira  ",
                "personality": "Careful",
                "knowledge": ["Private recollection"],
                "current_mood": "Curious",
            },
            "body": {
                "name": "Mira's body",
                "physical_description": "Tall",
                "outfit": "Blue coat",
            },
        },
        "avatar": None,
        "revision": 5 if replace else 1,
        "created_at": expected.created_at.isoformat(),
        "updated_at": now.isoformat(),
    }
    events: list[str] = []

    def name_child(initial: str, *, max_length: int) -> PresetName:
        assert initial == " mira " and max_length == 64
        assert not lock.locked()
        return PresetName("mira")

    def read_child(initial: RecordInput, *, store: FileStore) -> RecordRead:
        assert lock.locked()
        assert store.root == tmp_path
        assert initial.name == PresetName("mira")
        events.append(initial.directory)
        return RecordRead(None if initial.directory == "characters" else current)

    def encode_child(initial: PresetRecord) -> dict[str, JsonValue]:
        assert lock.locked()
        assert initial == expected
        events.append("encode")
        return deepcopy(document)

    class LockedStore(FileStore):
        def write_json(self, relative: str, value: JsonValue) -> WriteReceipt:
            assert lock.locked()
            assert value == document
            events.append("write")
            return super().write_json(relative, value)

    monkeypatch.setattr(naming, "run", name_child)
    monkeypatch.setattr(reading, "run", read_child)
    monkeypatch.setattr(encoding, "run", encode_child)
    store = LockedStore(tmp_path)
    clock = FixedClock(now)
    initial = Input(" mira ", character(), None, 4 if replace else None, replace)
    output = await run(initial, store=store, assets=store, locks=locks, clock=clock)
    assert output.publication is PublicationStatus.DURABLE
    assert output.view.revision == expected.revision
    assert output.view.created_at == expected.created_at
    assert output.view.updated_at == now
    assert output.view.character == initial.character
    assert output.view.character is not initial.character
    assert store.read_json("presets/mira.json") == document
    assert events == ["characters", "presets", "encode", "write"]
    assert clock.calls == 1
    assert not lock.locked()
