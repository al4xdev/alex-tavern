"""Real save/name/record/avatar/encode runs with typed leaves; no actual publication."""

import asyncio
import base64
import hashlib
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

import pytest
from test_preset_avatar_connections import with_header_avatar
from test_preset_read_connections import Absent, Case, Fixture, available, prepare

from backend_logic.catalog.presets.contracts import (
    AvatarDefinition,
    AvatarReference,
    PresetName,
    PresetRecord,
    PresetView,
    StoredAvatar,
)
from backend_logic.catalog.presets.errors import PresetConflictError, PresetValidationError
from backend_logic.catalog.presets.save.avatar.container import Container as AvatarContainer
from backend_logic.catalog.presets.save.avatar.contracts import Dimensions
from backend_logic.catalog.presets.save.avatar.pipeline import Pipe as AvatarPipe
from backend_logic.catalog.presets.save.container import Container
from backend_logic.catalog.presets.save.contracts import (
    AvatarSelection,
    Clock,
    Input,
    Output,
    PresetResultError,
)
from backend_logic.catalog.presets.save.encode.container import Container as EncodeContainer
from backend_logic.catalog.presets.save.encode.pipeline import Pipe as EncodePipe
from backend_logic.catalog.presets.save.pipeline import Pipe
from backend_logic.catalog.presets.save.run import run
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)

type Outcome = Literal[
    "create",
    "retain",
    "replace_image",
    "stale",
    "unconfirmed",
    "missing",
    "builtin",
    "avatar_failure",
    "projection_failure",
    "before_publication",
    "after_publication",
    "durable_write_error",
    "result_failure",
]
type Event = Literal[
    "character",
    "builtin",
    "retain",
    "avatar_decode",
    "avatar_inspect",
    "avatar_dimensions",
    "avatar_digest",
    "avatar_output",
    "time",
    "revision",
    "record",
    "encode",
    "encode_output",
    "view",
    "path",
    "commit",
    "output",
]


@dataclass
class FixedClock:
    instant: datetime
    calls: int = 0

    def now(self) -> datetime:
        self.calls += 1
        return self.instant


@dataclass
class Scenario:
    reads: Case
    outcome: Outcome
    initial: Input
    expected: PresetRecord
    document: dict[str, JsonValue]
    submitted: StoredAvatar
    clock: FixedClock
    events: list[Event] = field(default_factory=list)
    write_error: AtomicWriteError | None = None
    result_error: RuntimeError | None = None


@dataclass
class Simulation(Container):
    scenario: Scenario | None = None


class SimulatedSave(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    # Name, both record readers, avatar admission and encoding inherit REAL child wiring.
    def admit_character(self) -> Self:
        if self.container.input is None or self.container.scenario is None:
            raise RuntimeError("character fixture requires input/scenario")
        scenario = self.container.scenario
        if self.container.builtin_read is not None or self.container.current_read is not None:
            raise AssertionError("pure admission must precede source reads")
        self.container.character = deepcopy(self.container.input.character)
        scenario.events.append("character")
        return self

    def reject_builtin(self) -> Self:
        if self.container.builtin_read is None or self.container.scenario is None:
            raise RuntimeError("builtin protection requires completed lookup")
        self.container.scenario.events.append("builtin")
        if self.container.builtin_read.record is not None:
            raise PresetConflictError("builtin_character", "synthetic immutable builtin")
        self.container.builtin_absent = True
        return self

    def retain_avatar(self) -> Self:
        if self.container.current_read is None or self.container.scenario is None:
            raise RuntimeError("retention requires completed current lookup")
        current = self.container.current_read.record
        self.container.avatar = AvatarSelection(
            None if current is None else deepcopy(current.avatar)
        )
        self.container.scenario.events.append("retain")
        return self

    def read_time(self, *, clock: Clock) -> Self:
        if self.container.avatar is None or self.container.scenario is None:
            raise RuntimeError("time sampling requires completed avatar preparation")
        scenario = self.container.scenario
        if (
            clock is not scenario.clock
            or not scenario.reads.locks.named("preset", scenario.reads.name).locked()
        ):
            raise AssertionError("time source must be passed explicitly and sampled under lock")
        self.container.timestamp = clock.now()
        scenario.events.append("time")
        return self

    def admit_write(self, *, initial_revision: Literal[1]) -> Self:
        if self.container.input is None or self.container.current_read is None:
            raise RuntimeError("revision admission requires input/current lookup")
        if self.container.timestamp is None or self.container.scenario is None:
            raise RuntimeError("revision admission requires sampled time")
        self.container.scenario.events.append("revision")
        current = self.container.current_read.record
        if current is None:
            if self.container.input.replace or self.container.input.expected_revision is not None:
                raise PresetConflictError("preset_missing", "synthetic missing replacement target")
            self.container.revision = initial_revision
            self.container.created_at = self.container.timestamp
        else:
            if not self.container.input.replace:
                raise PresetConflictError(
                    "replace_confirmation_required", "synthetic unconfirmed replace"
                )
            if self.container.input.expected_revision != current.revision:
                raise PresetConflictError("revision_conflict", "synthetic stale revision")
            self.container.revision = current.revision + 1
            self.container.created_at = current.created_at
        return self

    def prepare_record(self, *, schema_version: Literal[1]) -> Self:
        if (
            self.container.name is None
            or self.container.character is None
            or self.container.avatar is None
        ):
            raise RuntimeError("record requires admitted name/character/avatar")
        if (
            self.container.revision is None
            or self.container.created_at is None
            or self.container.timestamp is None
        ):
            raise RuntimeError("record requires admitted revision/timestamps")
        if self.container.scenario is None:
            raise RuntimeError("record fixture requires scenario")
        self.container.record = PresetRecord(
            schema_version,
            self.container.name,
            self.container.character,
            self.container.avatar.value,
            self.container.revision,
            self.container.created_at,
            self.container.timestamp,
        )
        self.container.scenario.events.append("record")
        return self

    def prepare_owner_view(self) -> Self:
        if self.container.record is None or self.container.scenario is None:
            raise RuntimeError("view requires prepared record")
        scenario = self.container.scenario
        scenario.events.append("view")
        if scenario.outcome == "projection_failure":
            raise ValueError("synthetic projection failure")
        record = self.container.record
        image = record.avatar
        avatar = (
            None
            if image is None
            else AvatarReference(
                record.preset_name, record.revision, image.media_type, image.sha256, image.size
            )
        )
        self.container.view = PresetView(
            record.schema_version,
            record.preset_name,
            deepcopy(record.character),
            avatar,
            record.revision,
            record.created_at,
            record.updated_at,
            "user",
        )
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        if self.container.name is None or self.container.scenario is None:
            raise RuntimeError("path requires admitted name")
        if (directory, suffix) != ("presets", ".json"):
            raise AssertionError("save changed the existing record location")
        self.container.relative_path = f"{directory}/{self.container.name}{suffix}"
        self.container.scenario.events.append("path")
        return self

    def commit(self, *, store: FileStore) -> Self:
        scenario = self.container.scenario
        if scenario is None or self.container.relative_path is None:
            raise RuntimeError("publication fixture requires prepared path/scenario")
        if self.container.document != scenario.document or self.container.view is None:
            raise AssertionError(
                "publication must use encoded data after successful owner projection"
            )
        if store.root != scenario.reads.store.root:
            raise AssertionError("publication must target the mutable source")
        if not scenario.reads.locks.named("preset", scenario.reads.name).locked():
            raise AssertionError("publication lost the source lookup's normalized lock")
        scenario.events.append("commit")
        status = (
            PublicationStatus.NOT_PUBLISHED
            if scenario.outcome == "before_publication"
            else PublicationStatus.PUBLISHED_NOT_DURABLE
            if scenario.outcome == "after_publication"
            else PublicationStatus.DURABLE
        )
        self.container.receipt = WriteReceipt(
            store.root / self.container.relative_path, status, None
        )
        if status is not PublicationStatus.DURABLE or scenario.outcome == "durable_write_error":
            scenario.write_error = AtomicWriteError(self.container.receipt, "synthetic_publication")
            raise scenario.write_error
        return self

    def materialize(self) -> Output:
        if (
            self.container.scenario is None
            or self.container.view is None
            or self.container.receipt is None
        ):
            raise RuntimeError("save output requires view/receipt")
        scenario = self.container.scenario
        scenario.events.append("output")
        if scenario.outcome == "result_failure":
            scenario.result_error = RuntimeError("synthetic terminal failure")
            raise scenario.result_error
        if self.container.receipt.status is not PublicationStatus.DURABLE:
            raise AssertionError("partial publication cannot be a success product")
        return Output(self.container.view, self.container.receipt.status)


@dataclass
class AvatarSimulation(AvatarContainer):
    scenario: Scenario | None = None


class SimulatedAvatar(AvatarPipe):
    def __init__(self) -> None:
        self.container: AvatarSimulation = AvatarSimulation()

    def decode_base64(self, *, validate: Literal[True]) -> Self:
        scenario = self.container.scenario
        if scenario is None or self.container.input != scenario.initial.avatar:
            raise AssertionError("avatar child received another candidate")
        scenario.events.append("avatar_decode")
        if scenario.outcome == "avatar_failure":
            raise PresetValidationError("invalid_avatar", "synthetic malformed avatar")
        if not validate:
            raise AssertionError("avatar run weakened strict decoding")
        self.container.data = scenario.submitted.data
        return self

    def inspect_container(self, *, max_bytes: int) -> Self:
        scenario = self.container.scenario
        if scenario is None or self.container.data != scenario.submitted.data:
            raise AssertionError("image inspection did not receive decoded fixture bytes")
        if max_bytes != 256 * 1024:
            raise AssertionError("image size policy changed")
        self.container.dimensions = Dimensions(256, 256)
        scenario.events.append("avatar_inspect")
        return self

    def admit_dimensions(self, *, width: int, height: int) -> Self:
        if self.container.dimensions != Dimensions(width, height) or (width, height) != (256, 256):
            raise AssertionError("dimension handoff or source policy changed")
        if self.container.scenario is None:
            raise RuntimeError("dimensions fixture requires scenario")
        self.container.admitted = True
        self.container.scenario.events.append("avatar_dimensions")
        return self

    def fingerprint(self, *, algorithm: Literal["sha256"]) -> Self:
        scenario = self.container.scenario
        if scenario is None or self.container.admitted is not True or algorithm != "sha256":
            raise AssertionError("fingerprint requires admitted image and declared algorithm")
        self.container.sha256 = scenario.submitted.sha256
        scenario.events.append("avatar_digest")
        return self

    def materialize(self) -> StoredAvatar:
        if (
            self.container.input is None
            or self.container.data is None
            or self.container.sha256 is None
        ):
            raise RuntimeError("image output requires decoded data/digest")
        if self.container.scenario is None or self.container.admitted is not True:
            raise RuntimeError("image output requires completed admission")
        self.container.scenario.events.append("avatar_output")
        return StoredAvatar(
            self.container.input.media_type,
            self.container.data,
            self.container.sha256,
            len(self.container.data),
        )


@dataclass
class Encoding(EncodeContainer):
    scenario: Scenario | None = None


class SimulatedEncoder(EncodePipe):
    def __init__(self) -> None:
        self.container: Encoding = Encoding()

    def encode_fields(
        self, *, timestamp_format: Literal["iso8601"], avatar_encoding: Literal["base64"]
    ) -> Self:
        scenario = self.container.scenario
        if scenario is None or self.container.input != scenario.expected:
            raise AssertionError("encoder did not receive the prepared expected record")
        if (timestamp_format, avatar_encoding) != ("iso8601", "base64"):
            raise AssertionError("codec choices changed")
        self.container.document = deepcopy(scenario.document)
        scenario.events.append("encode")
        return self

    def materialize(self) -> dict[str, JsonValue]:
        if self.container.document is None or self.container.scenario is None:
            raise RuntimeError("encoded output requires completed serialization")
        self.container.scenario.events.append("encode_output")
        return self.container.document


def prepare_save(
    root: Path, monkeypatch: pytest.MonkeyPatch, outcome: Outcome
) -> tuple[Scenario, SimulatedSave]:
    name = PresetName("shared-card")
    old = with_header_avatar(name, "Old", 7)
    old_image = old.record.avatar
    if old_image is None:
        raise AssertionError("existing record fixture requires an avatar")
    # A RIFF JUNK chunk makes replacement bytes/digest distinct, while retaining header admission.
    expanded = old_image.data + b"JUNK" + (2).to_bytes(4, "little") + b"ok"
    data = expanded[:4] + (len(expanded) - 8).to_bytes(4, "little") + expanded[8:]
    submitted = StoredAvatar("image/webp", data, hashlib.sha256(data).hexdigest(), len(data))
    candidate = AvatarDefinition("image/webp", base64.b64encode(data).decode("ascii"))
    if outcome == "avatar_failure":
        candidate = AvatarDefinition("image/webp", "malformed-base64")
    user: Fixture = Absent("missing") if outcome in {"create", "missing"} else old
    builtin: Fixture = available(name, "Builtin", 1) if outcome == "builtin" else Absent("missing")
    reads = prepare(root, monkeypatch, user, builtin)
    clock = FixedClock(datetime(2026, 2, 3, 4, 5, tzinfo=UTC))
    prepared = available(name, "Edited", 1 if outcome == "create" else 8)
    prepared.record.updated_at = clock.instant
    if outcome == "create":
        prepared.record.created_at = clock.instant
    prepared.record.avatar = (
        submitted
        if outcome == "replace_image"
        else None
        if outcome == "create"
        else deepcopy(old_image)
    )
    document = prepared.document.value
    if not isinstance(document, dict):
        raise AssertionError("record fixture must be an external JSON object")
    document["created_at"] = prepared.record.created_at.isoformat()
    document["updated_at"] = clock.instant.isoformat()
    image = prepared.record.avatar
    document["avatar"] = (
        None
        if image is None
        else {
            "media_type": image.media_type,
            "data_base64": base64.b64encode(image.data).decode("ascii"),
            "sha256": image.sha256,
            "size": image.size,
        }
    )
    initial = Input(
        reads.initial.name,
        deepcopy(prepared.record.character),
        candidate if outcome in {"replace_image", "avatar_failure"} else None,
        None if outcome == "create" else 6 if outcome == "stale" else 7,
        outcome not in {"create", "unconfirmed"},
    )
    scenario = Scenario(reads, outcome, initial, prepared.record, document, submitted, clock)
    fake = SimulatedSave()
    fake.container.scenario = scenario

    def factory(value: Input) -> Pipe:
        fake.container.input = value
        return fake

    def avatar_factory(value: AvatarDefinition) -> AvatarPipe:
        pipe = SimulatedAvatar()
        pipe.container.input = value
        pipe.container.scenario = scenario
        return pipe

    def encoder_factory(value: PresetRecord) -> EncodePipe:
        pipe = SimulatedEncoder()
        pipe.container.input = value
        pipe.container.scenario = scenario
        return pipe

    monkeypatch.setattr(Pipe, "get", staticmethod(factory))
    monkeypatch.setattr(AvatarPipe, "get", staticmethod(avatar_factory))
    monkeypatch.setattr(EncodePipe, "get", staticmethod(encoder_factory))
    return scenario, fake


@pytest.mark.parametrize(
    "outcome",
    [
        "create",
        "retain",
        "replace_image",
        "stale",
        "unconfirmed",
        "missing",
        "builtin",
        "avatar_failure",
        "projection_failure",
        "before_publication",
        "after_publication",
        "durable_write_error",
        "result_failure",
    ],
)
async def test_real_save_graph_preserves_revision_avatar_and_publication_knowledge(
    outcome: Outcome, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenario, fake = prepare_save(tmp_path, monkeypatch, outcome)
    before = deepcopy(
        (scenario.initial, scenario.reads.user, scenario.reads.builtin, scenario.document)
    )
    reads = scenario.reads
    invocation = run(
        scenario.initial,
        store=reads.store,
        assets=reads.assets,
        locks=reads.locks,
        clock=scenario.clock,
    )
    if outcome in {"stale", "unconfirmed", "missing", "builtin"}:
        with pytest.raises(PresetConflictError) as caught:
            await invocation
        assert (
            caught.value.code
            == {
                "stale": "revision_conflict",
                "unconfirmed": "replace_confirmation_required",
                "missing": "preset_missing",
                "builtin": "builtin_character",
            }[outcome]
        )
        assert "commit" not in scenario.events
    elif outcome in {"avatar_failure", "projection_failure"}:
        with pytest.raises(ValueError):
            await invocation
        assert "commit" not in scenario.events
    elif outcome in {"before_publication", "after_publication", "durable_write_error"}:
        with pytest.raises(AtomicWriteError) as failed_write:
            await invocation
        assert failed_write.value is scenario.write_error
        assert failed_write.value.receipt is fake.container.receipt
        assert failed_write.value.receipt.published == (outcome != "before_publication")
        assert failed_write.value.receipt.durable == (outcome == "durable_write_error")
        assert "output" not in scenario.events
    elif outcome == "result_failure":
        with pytest.raises(PresetResultError) as failed_result:
            await invocation
        assert failed_result.value.receipt is fake.container.receipt
        assert failed_result.value.receipt.status is PublicationStatus.DURABLE
        assert failed_result.value.__cause__ is scenario.result_error
    else:
        result = await invocation
        assert result.publication is PublicationStatus.DURABLE
        assert result.view.character == scenario.expected.character
        assert result.view.revision == scenario.expected.revision
        assert result.view.created_at == scenario.expected.created_at
        assert result.view.updated_at == scenario.clock.instant
        assert result.view.origin == "user"
        image = scenario.expected.avatar
        assert result.view.avatar == (
            None
            if image is None
            else AvatarReference(
                scenario.expected.preset_name,
                scenario.expected.revision,
                image.media_type,
                image.sha256,
                image.size,
            )
        )
        assert scenario.events[-3:] == ["path", "commit", "output"]
    commits = (
        1
        if outcome
        in {
            "create",
            "retain",
            "replace_image",
            "before_publication",
            "after_publication",
            "durable_write_error",
            "result_failure",
        }
        else 0
    )
    assert scenario.events.count("commit") == commits
    assert scenario.events.count("avatar_decode") == (
        1 if outcome in {"replace_image", "avatar_failure"} else 0
    )
    assert scenario.clock.calls == (0 if outcome in {"builtin", "avatar_failure"} else 1)
    assert [value.directory for value in reads.inputs] == (
        ["characters"] if outcome == "builtin" else ["characters", "presets"]
    )
    assert (scenario.initial, reads.user, reads.builtin, scenario.document) == before
    assert not reads.locks.named("preset", reads.name).locked()
    assert list(reads.store.root.iterdir()) == list(reads.assets.root.iterdir()) == []


async def test_save_can_admit_input_while_another_owner_holds_lock_but_cannot_read_or_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenario, fake = prepare_save(tmp_path, monkeypatch, "retain")
    reads = scenario.reads
    lock = reads.locks.named("preset", reads.name)
    async with lock:
        task = asyncio.create_task(
            run(
                scenario.initial,
                store=reads.store,
                assets=reads.assets,
                locks=reads.locks,
                clock=scenario.clock,
            )
        )
        try:
            await asyncio.wait_for(reads.prepared.wait(), timeout=1)
            assert reads.inputs == []
            assert scenario.events == ["character"]
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert lock.locked()
    assert scenario.clock.calls == 0
    assert fake.container.receipt is None
    assert not lock.locked()
