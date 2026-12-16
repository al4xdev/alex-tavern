"""Production bootstrap with temporary storage and typed external installer/diagnostic ports."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend_logic.runtime.bootstrap.experience.contracts import (
    AlreadyRecorded,
    Applied,
    BootstrapResultError,
    Deferred,
    ExperienceId,
    Failure,
    Stage,
)
from backend_logic.runtime.bootstrap.experience.pipeline import Pipe
from backend_logic.runtime.bootstrap.experience.run import run
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)


@dataclass
class Ports:
    fail_at: Stage | None = None
    report_error: bool = False
    instant: datetime = field(default_factory=lambda: datetime(2026, 3, 4, tzinfo=UTC))
    calls: list[str] = field(default_factory=list)
    failures: list[Failure] = field(default_factory=list)
    causes: list[Exception] = field(default_factory=list)
    error: ValueError = field(default_factory=lambda: ValueError("private-token-in-exception"))

    def sync_hub(self, *, force: bool) -> None:
        assert force is True
        self.calls.append("hub_sync")
        if self.fail_at == "hub_sync":
            raise self.error

    def activate(self, experience_id: ExperienceId) -> None:
        assert experience_id == ExperienceId("before_the_war")
        self.calls.append("activation")
        if self.fail_at == "activation":
            raise self.error

    def rebuild_environment(self) -> None:
        self.calls.append("environment")
        if self.fail_at == "environment":
            raise self.error

    def deferred(self, failure: Failure, *, cause: Exception) -> None:
        self.calls.append("report")
        self.failures.append(failure)
        self.causes.append(cause)
        if self.report_error:
            raise OSError("diagnostic sink failed")

    def now(self) -> datetime:
        self.calls.append("clock")
        return self.instant


def installed_pipe(store: FileStore, ports: Ports) -> Pipe:
    return (
        Pipe.get(store.root)
        .read_marker(store=store, relative_path="plugins/bootstrap.json")
        .sync_hub(installer=ports, force=True)
        .activate(installer=ports, experience_id=ExperienceId("before_the_war"))
        .rebuild_environment(installer=ports)
    )


@pytest.mark.parametrize("sentinel", [False, 0, "", [], {}, {"unrelated": "value"}])
def test_non_null_marker_skips_without_validating_installation(
    tmp_path: Path, sentinel: JsonValue
) -> None:
    store = FileStore(tmp_path)
    store.write_json("plugins/bootstrap.json", sentinel)
    before = store.read_bytes("plugins/bootstrap.json")
    ports = Ports()
    assert run(store, installer=ports, reporter=ports, now=ports.now) == AlreadyRecorded()
    assert ports.calls == []
    assert store.read_bytes("plugins/bootstrap.json") == before


@pytest.mark.parametrize("null_marker", [False, True])
def test_absent_or_null_marker_installs_and_publishes_exact_source_fields(
    tmp_path: Path, null_marker: bool
) -> None:
    store = FileStore(tmp_path)
    if null_marker:
        store.write_json("plugins/bootstrap.json", None)
    ports = Ports()
    output = run(store, installer=ports, reporter=ports, now=ports.now)
    assert isinstance(output, Applied)
    assert output.publication is PublicationStatus.DURABLE
    assert output.marker.experience_id == ExperienceId("before_the_war")
    assert output.marker.applied_at == ports.instant
    assert store.read_json("plugins/bootstrap.json") == {
        "experience_id": "before_the_war",
        "applied_at": "2026-03-04T00:00:00+00:00",
    }
    assert ports.calls == ["hub_sync", "activation", "environment", "clock"]
    assert run(store, installer=ports, reporter=ports, now=ports.now) == AlreadyRecorded()
    assert ports.calls == ["hub_sync", "activation", "environment", "clock"]
    assert not (tmp_path / "config.json").exists()


@pytest.mark.parametrize("corrupt", [b"{broken", b"\xff"])
def test_unreadable_marker_aborts_before_installer(tmp_path: Path, corrupt: bytes) -> None:
    store = FileStore(tmp_path)
    store.write_bytes("plugins/bootstrap.json", corrupt)
    ports = Ports()
    with pytest.raises(ValueError):
        run(store, installer=ports, reporter=ports, now=ports.now)
    assert ports.calls == []
    assert store.read_bytes("plugins/bootstrap.json") == corrupt


@pytest.mark.parametrize("stage", ["hub_sync", "activation", "environment"])
def test_installer_failure_is_deferred_and_only_retried_on_next_run(
    tmp_path: Path, stage: Stage
) -> None:
    store = FileStore(tmp_path)
    ports = Ports(fail_at=stage)
    output = run(store, installer=ports, reporter=ports, now=ports.now)
    assert output == Deferred(Failure(stage, "ValueError"))
    assert ports.failures == [Failure(stage, "ValueError")]
    assert ports.causes == [ports.error]
    assert "private-token" not in repr(output)
    expected = ["hub_sync", "activation", "environment"]
    assert ports.calls == expected[: expected.index(stage) + 1] + ["report"]
    assert not (tmp_path / "plugins").exists()
    ports.fail_at = None
    ports.calls.clear()
    assert isinstance(run(store, installer=ports, reporter=ports, now=ports.now), Applied)
    assert ports.calls == ["hub_sync", "activation", "environment", "clock"]


def test_reporter_failure_propagates_without_marker_or_retry(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    ports = Ports(fail_at="activation", report_error=True)
    with pytest.raises(OSError, match="diagnostic sink failed"):
        run(store, installer=ports, reporter=ports, now=ports.now)
    assert ports.calls == ["hub_sync", "activation", "report"]
    assert not (tmp_path / "plugins").exists()


class PublicationStore(FileStore):
    """Inject storage-boundary receipts; never replace a bootstrap method."""

    def __init__(self, root: Path, status: PublicationStatus, *, fail: bool) -> None:
        super().__init__(root)
        self.receipt = WriteReceipt(self.path("plugins/bootstrap.json"), status, 90)
        self.error = AtomicWriteError(self.receipt, "synthetic_storage")
        self.fail = fail
        self.writes = 0

    def write_json(self, relative: str, value: JsonValue) -> WriteReceipt:
        assert relative == "plugins/bootstrap.json"
        assert value == {
            "experience_id": "before_the_war",
            "applied_at": "2026-03-04T00:00:00+00:00",
        }
        self.writes += 1
        if self.fail:
            raise self.error
        return self.receipt


@pytest.mark.parametrize("status", list(PublicationStatus))
def test_publication_errors_preserve_receipts_without_deferring_or_republishing(
    tmp_path: Path, status: PublicationStatus
) -> None:
    store = PublicationStore(tmp_path, status, fail=True)
    ports = Ports()
    pipe = installed_pipe(store, ports).prepare_marker(now=ports.now)
    with pytest.raises(AtomicWriteError) as raised:
        pipe.publish_marker(store=store)
    assert raised.value is store.error
    assert pipe.container.receipt is store.receipt
    assert ports.failures == []
    with pytest.raises(RuntimeError, match="already been attempted"):
        pipe.publish_marker(store=store)
    assert store.writes == 1
    assert ports.calls == ["hub_sync", "activation", "environment", "clock"]


@pytest.mark.parametrize("status", list(PublicationStatus))
def test_run_does_not_defer_publication_error(tmp_path: Path, status: PublicationStatus) -> None:
    store = PublicationStore(tmp_path, status, fail=True)
    ports = Ports()
    with pytest.raises(AtomicWriteError) as raised:
        run(store, installer=ports, reporter=ports, now=ports.now)
    assert raised.value is store.error
    assert store.writes == 1
    assert ports.failures == []


@pytest.mark.parametrize(
    "status", [PublicationStatus.NOT_PUBLISHED, PublicationStatus.PUBLISHED_NOT_DURABLE]
)
def test_returned_non_durable_receipt_cannot_materialize_success(
    tmp_path: Path, status: PublicationStatus
) -> None:
    store = PublicationStore(tmp_path, status, fail=False)
    ports = Ports()
    with pytest.raises(BootstrapResultError) as raised:
        run(store, installer=ports, reporter=ports, now=ports.now)
    assert raised.value.receipt is store.receipt
    assert isinstance(raised.value.__cause__, RuntimeError)
    assert store.writes == 1
    assert ports.failures == []


def test_timestamp_is_aware_utc_and_materialize_is_read_only(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    ports = Ports(instant=datetime(2026, 3, 4, 3, tzinfo=timezone(timedelta(hours=3))))
    pipe = installed_pipe(store, ports).prepare_marker(now=ports.now).publish_marker(store=store)
    output = pipe.materialize()
    assert isinstance(output, Applied)
    assert output.marker.applied_at == datetime(2026, 3, 4, tzinfo=UTC)
    assert output.marker.applied_at.tzinfo is UTC
    before = store.read_bytes("plugins/bootstrap.json")
    assert pipe.materialize() == output
    assert store.read_bytes("plugins/bootstrap.json") == before
    assert ports.calls.count("clock") == 1


def test_naive_timestamp_fails_after_installation_without_publishing(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    ports = Ports(instant=datetime(2026, 3, 4))
    with pytest.raises(ValueError, match="aware timestamp"):
        run(store, installer=ports, reporter=ports, now=ports.now)
    assert ports.calls == ["hub_sync", "activation", "environment", "clock"]
    assert ports.failures == []
    assert not (tmp_path / "plugins").exists()


def test_incomplete_segments_fail_explicitly_without_effects(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    ports = Ports()
    pipe = Pipe.get(tmp_path)
    with pytest.raises(RuntimeError, match="observed present"):
        pipe.observe_existing()
    with pytest.raises(RuntimeError, match="incomplete installer"):
        pipe.defer(error=ports.error, reporter=ports)
    with pytest.raises(RuntimeError, match="completed first-boot"):
        pipe.prepare_marker(now=ports.now)
    with pytest.raises(RuntimeError, match="prepared marker"):
        pipe.publish_marker(store=store)
    with pytest.raises(RuntimeError, match="durable receipt"):
        pipe.materialize()
    with pytest.raises(RuntimeError, match="initial store root"):
        Pipe.get(tmp_path / "different").read_marker(store=store, relative_path="marker.json")
    assert ports.calls == []
    assert list(tmp_path.iterdir()) == []
