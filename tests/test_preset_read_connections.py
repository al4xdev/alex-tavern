"""Real preset/name/read/record runs with typed leaves; no codec/projection behavior claim."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

import pytest

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.catalog.presets.contracts import (
    AvatarReference,
    LocatedPreset,
    PresetName,
    PresetRecord,
    PresetView,
    RecordRead,
)
from backend_logic.catalog.presets.name.container import Container as NameContainer
from backend_logic.catalog.presets.name.pipeline import Pipe as NamePipe
from backend_logic.catalog.presets.read.container import Container as ReadContainer
from backend_logic.catalog.presets.read.contracts import Input
from backend_logic.catalog.presets.read.pipeline import Pipe as ReadPipe
from backend_logic.catalog.presets.read.run import run
from backend_logic.catalog.presets.record.read.container import Container as RecordContainer
from backend_logic.catalog.presets.record.read.contracts import DocumentRead
from backend_logic.catalog.presets.record.read.contracts import Input as RecordInput
from backend_logic.catalog.presets.record.read.pipeline import Pipe as RecordPipe
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


@dataclass
class Available:
    document: DocumentRead
    record: PresetRecord


@dataclass
class Absent:
    reason: Literal["missing", "null"]


@dataclass
class Rejected:
    reason: Literal["malformed_json", "unreadable", "invalid_record"]


type Fixture = Available | Absent | Rejected
type Event = (
    tuple[Literal["parent"], Literal["validate", "select", "view", "output"]]
    | tuple[Literal["presets", "characters"], Literal["path", "read", "decode", "output"]]
)


@dataclass
class Case:
    initial: Input
    name: PresetName
    user: Fixture
    builtin: Fixture
    store: FileStore
    assets: FileStore
    locks: LockRegistry
    prepared: asyncio.Event = field(default_factory=asyncio.Event)
    events: list[Event] = field(default_factory=list)
    inputs: list[RecordInput] = field(default_factory=list)


@dataclass
class NameSimulation(NameContainer):
    case: Case | None = None


@dataclass
class ReadSimulation(ReadContainer):
    case: Case | None = None


@dataclass
class RecordSimulation(RecordContainer):
    case: Case | None = None
    fixture: Fixture | None = None


class SimulatedName(NamePipe):
    def __init__(self) -> None:
        self.container: NameSimulation = NameSimulation()

    def strip_whitespace(self) -> Self:
        case = self.container.case
        if case is None or self.container.input is None:
            raise RuntimeError("name fixture requires case/input")
        if self.container.input != case.initial.name:
            raise AssertionError("name child received different caller text")
        self.container.normalized = str(case.name)
        return self

    def validate_grammar(self, *, pattern: str, max_length: int) -> Self:
        case = self.container.case
        if case is None or self.container.normalized is None:
            raise RuntimeError("grammar fixture requires normalized input")
        if pattern != r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$" or max_length != 64:
            raise AssertionError("name run changed its declared grammar or length")
        if self.container.normalized != case.name:
            raise AssertionError("grammar received different normalized text")
        self.container.name = case.name
        return self

    def materialize(self) -> PresetName:
        case = self.container.case
        if case is None or self.container.name is None:
            raise RuntimeError("name output requires admitted fixture")
        case.events.append(("parent", "validate"))
        case.prepared.set()
        return self.container.name


class SimulatedRead(ReadPipe):
    def __init__(self) -> None:
        self.container: ReadSimulation = ReadSimulation()

    # Name admission and both record reads inherit the REAL child wiring.
    def select_source(self) -> Self:
        if self.container.case is None or self.container.user_read is None:
            raise RuntimeError("selection requires completed user read")
        user = self.container.user_read.record
        if user is not None:
            self.container.selected = LocatedPreset(user, "user")
        else:
            if self.container.builtin_read is None:
                raise RuntimeError("missing user requires completed builtin read")
            builtin = self.container.builtin_read.record
            if builtin is None:
                raise FileNotFoundError("synthetic preset absent in both roots")
            self.container.selected = LocatedPreset(builtin, "builtin")
        self.container.case.events.append(("parent", "select"))
        return self

    def project_owner_view(self) -> Self:
        if self.container.case is None or self.container.selected is None:
            raise RuntimeError("owner projection requires selected record")
        record = self.container.selected.record
        avatar = record.avatar
        reference = (
            None
            if avatar is None
            else AvatarReference(
                record.preset_name, record.revision, avatar.media_type, avatar.sha256, avatar.size
            )
        )
        self.container.view = PresetView(
            record.schema_version,
            record.preset_name,
            deepcopy(record.character),
            reference,
            record.revision,
            record.created_at,
            record.updated_at,
            self.container.selected.origin,
        )
        self.container.case.events.append(("parent", "view"))
        return self

    def materialize(self) -> PresetView:
        if self.container.case is None or self.container.view is None:
            raise RuntimeError("read output requires produced owner view")
        self.container.case.events.append(("parent", "output"))
        return self.container.view


class SimulatedRecord(RecordPipe):
    def __init__(self) -> None:
        self.container: RecordSimulation = RecordSimulation()

    def resolve_path(self, *, suffix: str) -> Self:
        if self.container.case is None or self.container.input is None:
            raise RuntimeError("record fixture requires case/input")
        initial = self.container.input
        if initial.name != self.container.case.name or suffix != ".json":
            raise AssertionError("record run received a different normalized name or suffix")
        self.container.relative_path = f"{initial.directory}/{initial.name}{suffix}"
        self.container.case.events.append((initial.directory, "path"))
        return self

    def read_document(self, *, store: FileStore) -> Self:
        case = self.container.case
        initial = self.container.input
        fixture = self.container.fixture
        if case is None or initial is None or fixture is None:
            raise RuntimeError("record fixture requires case/input/response")
        expected_store = case.store if initial.directory == "presets" else case.assets
        if store.root != expected_store.root:
            raise AssertionError("parent sent the wrong root to its record child")
        if not case.locks.named("preset", case.name).locked():
            raise AssertionError("read must hold the normalized-identity lock")
        if self.container.relative_path != f"{initial.directory}/{case.name}.json":
            raise AssertionError("record path differs from its prepared identity")
        case.events.append((initial.directory, "read"))
        if isinstance(fixture, Rejected):
            if fixture.reason == "malformed_json":
                raise ValueError("synthetic malformed JSON")
            if fixture.reason == "unreadable":
                raise PermissionError("synthetic unreadable preset")
            self.container.document = DocumentRead({"schema_version": 0})
        elif isinstance(fixture, Absent):
            self.container.document = DocumentRead(None)
        else:
            self.container.document = deepcopy(fixture.document)
        return self

    def decode_record(self, *, schema_version: Literal[1]) -> Self:
        case = self.container.case
        initial = self.container.input
        fixture = self.container.fixture
        if case is None or initial is None or fixture is None or self.container.document is None:
            raise RuntimeError("decoding fixture requires completed I/O and expected response")
        if schema_version != 1:
            raise AssertionError("record run changed the existing preset schema")
        case.events.append((initial.directory, "decode"))
        if isinstance(fixture, Rejected):
            raise ValueError("synthetic invalid preset record")
        if isinstance(fixture, Absent):
            if self.container.document.value is not None:
                raise AssertionError("absence fixture received a non-null document")
            self.container.decoded = RecordRead(None)
        else:
            if self.container.document != fixture.document:
                raise AssertionError("codec received a different document from the I/O stage")
            self.container.decoded = RecordRead(deepcopy(fixture.record))
        return self

    def materialize(self) -> RecordRead:
        if (
            self.container.case is None
            or self.container.input is None
            or self.container.decoded is None
        ):
            raise RuntimeError("record output requires completed decoding")
        self.container.case.events.append((self.container.input.directory, "output"))
        return self.container.decoded


def available(name: PresetName, label: str, revision: int) -> Available:
    moment = datetime(2026, 1, 1, tzinfo=UTC)
    character = CharacterDefinition(
        MindDefinition(label, knowledge=[f"Prior privado de {label}"]),
        BodyDefinition(label, outfit=f"Roupa de {label}"),
    )
    record = PresetRecord(1, name, character, None, revision, moment, moment)
    document = DocumentRead(
        {
            "schema_version": 1,
            "preset_name": str(name),
            "revision": revision,
            "created_at": moment.isoformat(),
            "updated_at": moment.isoformat(),
            "avatar": None,
            "character": {
                "mind": {
                    "name": label,
                    "personality": "",
                    "knowledge": [f"Prior privado de {label}"],
                    "current_mood": "",
                },
                "body": {"name": label, "physical_description": "", "outfit": f"Roupa de {label}"},
            },
        }
    )
    return Available(document, record)


def prepare(root: Path, monkeypatch: pytest.MonkeyPatch, user: Fixture, builtin: Fixture) -> Case:
    user_root, asset_root = root / "mutable", root / "assets"
    user_root.mkdir(mode=0o700)
    asset_root.mkdir(mode=0o700)
    case = Case(
        Input("  shared-card  "),
        PresetName("shared-card"),
        user,
        builtin,
        FileStore(user_root),
        FileStore(asset_root),
        LockRegistry(),
    )

    def name_factory(value: str) -> NamePipe:
        pipe = SimulatedName()
        pipe.container.input = value
        pipe.container.case = case
        return pipe

    def read_factory(value: Input) -> ReadPipe:
        pipe = SimulatedRead()
        pipe.container.input = value
        pipe.container.case = case
        return pipe

    def record_factory(value: RecordInput) -> RecordPipe:
        case.inputs.append(deepcopy(value))
        pipe = SimulatedRecord()
        pipe.container.input = value
        pipe.container.case = case
        pipe.container.fixture = case.user if value.directory == "presets" else case.builtin
        return pipe

    monkeypatch.setattr(NamePipe, "get", staticmethod(name_factory))
    monkeypatch.setattr(ReadPipe, "get", staticmethod(read_factory))
    monkeypatch.setattr(RecordPipe, "get", staticmethod(record_factory))
    return case


@pytest.mark.parametrize("user_presence", ["present", "missing", "null"])
async def test_real_parent_branch_and_record_runs_choose_origin_without_mutating_inputs(
    user_presence: Literal["present", "missing", "null"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = PresetName("shared-card")
    user: Fixture = (
        available(name, "User", 7) if user_presence == "present" else Absent(user_presence)
    )
    builtin = available(name, "Builtin", 1)
    case = prepare(tmp_path, monkeypatch, user, builtin)
    before_input, before_user, before_builtin = (
        deepcopy(case.initial),
        deepcopy(user),
        deepcopy(builtin),
    )

    view = await run(case.initial, store=case.store, assets=case.assets, locks=case.locks)

    expected = user if isinstance(user, Available) else builtin
    assert view.character == expected.record.character
    assert view.revision == expected.record.revision
    assert view.preset_name == name
    assert view.origin == ("user" if user_presence == "present" else "builtin")
    assert (
        view.avatar is None
    )  # Positive fixtures omit avatars; byte/ref confusion has a static oracle.
    assert case.initial == before_input and user == before_user and builtin == before_builtin
    assert [value.directory for value in case.inputs] == (
        ["presets"] if user_presence == "present" else ["presets", "characters"]
    )
    assert case.events[-2:] == [("parent", "view"), ("parent", "output")]
    assert not case.locks.named("preset", name).locked()
    assert list(case.store.root.iterdir()) == list(case.assets.root.iterdir()) == []


@pytest.mark.parametrize("reason", ["malformed_json", "unreadable", "invalid_record"])
async def test_corrupt_or_unreadable_user_never_falls_back_to_valid_builtin(
    reason: Literal["malformed_json", "unreadable", "invalid_record"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = prepare(
        tmp_path, monkeypatch, Rejected(reason), available(PresetName("shared-card"), "Builtin", 1)
    )
    expected_error = PermissionError if reason == "unreadable" else ValueError

    with pytest.raises(expected_error):
        await run(case.initial, store=case.store, assets=case.assets, locks=case.locks)

    assert [value.directory for value in case.inputs] == ["presets"]
    assert ("parent", "view") not in case.events
    assert ("parent", "output") not in case.events
    assert not case.locks.named("preset", case.name).locked()


async def test_completed_absence_in_both_roots_is_not_a_default_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = prepare(tmp_path, monkeypatch, Absent("missing"), Absent("null"))
    with pytest.raises(FileNotFoundError, match="absent in both roots"):
        await run(case.initial, store=case.store, assets=case.assets, locks=case.locks)
    assert [value.directory for value in case.inputs] == ["presets", "characters"]
    assert ("parent", "output") not in case.events
    assert not case.locks.named("preset", case.name).locked()


async def test_padded_input_waits_for_normalized_lock_and_can_cancel_without_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = prepare(
        tmp_path, monkeypatch, available(PresetName("shared-card"), "User", 7), Absent("missing")
    )
    lock = case.locks.named("preset", case.name)
    async with lock:
        task = asyncio.create_task(
            run(case.initial, store=case.store, assets=case.assets, locks=case.locks)
        )
        try:
            await asyncio.wait_for(case.prepared.wait(), timeout=1)
            assert case.inputs == []
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert lock.locked()
    assert case.events == [("parent", "validate")]
    assert not lock.locked()
