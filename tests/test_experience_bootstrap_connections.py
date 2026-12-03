"""Real boot run and installer bridges; no hub, plugins, config or network are loaded."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

import pytest

from backend_logic.runtime.bootstrap.experience.container import Container
from backend_logic.runtime.bootstrap.experience.contracts import (
    AlreadyRecorded,
    Applied,
    BootstrapResultError,
    Deferred,
    ExperienceId,
    Failure,
    Marker,
    Output,
    Reporter,
    Stage,
)
from backend_logic.runtime.bootstrap.experience.pipeline import Pipe
from backend_logic.runtime.bootstrap.experience.run import run
from backend_logic.storage.files import AtomicWriteError, FileStore, PublicationStatus, WriteReceipt

type Case = Literal[
    "existing",
    "success",
    "read_error",
    "hub_sync",
    "activation",
    "environment",
    "report_error",
    "not_published",
    "not_durable",
    "durable_error",
    "result_error",
]


@dataclass
class Fixture:
    root: Path
    case: Case
    calls: list[str] = field(default_factory=list)
    failures: list[Failure] = field(default_factory=list)
    instant: datetime = field(default_factory=lambda: datetime(2026, 3, 4, tzinfo=UTC))
    write_error: AtomicWriteError | None = None
    terminal_error: RuntimeError | None = None
    reported_cause: Exception | None = field(default=None, repr=False)

    def now(self) -> datetime:
        self.calls.append("clock")
        return self.instant

    def sync_hub(self, *, force: bool) -> None:
        assert force is True
        self.calls.append("hub_sync")
        if self.case in {"hub_sync", "report_error"}:
            raise ValueError("synthetic-private-token-not-for-warning")

    def activate(self, experience_id: ExperienceId) -> None:
        self.calls.append(f"activate:{experience_id}")
        if self.case == "activation":
            raise ValueError("synthetic-private-token-not-for-warning")

    def rebuild_environment(self) -> None:
        self.calls.append("environment")
        if self.case == "environment":
            raise ValueError("synthetic-private-token-not-for-warning")

    def deferred(self, failure: Failure, *, cause: Exception) -> None:
        self.calls.append("warn")
        self.failures.append(failure)
        self.reported_cause = cause
        if self.case == "report_error":
            raise OSError("synthetic warning sink failure")


@dataclass
class Simulation(Container):
    fixture: Fixture | None = None


class SimulatedBoot(Pipe):
    def __init__(self) -> None:
        self.container: Simulation = Simulation()

    # sync_hub/activate/rebuild_environment are production bridges, NOT replaced.
    def read_marker(self, *, store: FileStore, relative_path: str) -> Self:
        fixture = self.container.fixture
        if fixture is None or store.root != fixture.root or self.container.input != fixture.root:
            raise AssertionError("marker read received a different root")
        assert relative_path == "plugins/bootstrap.json"
        fixture.calls.append("read")
        if fixture.case == "read_error":
            raise OSError("synthetic unreadable marker")
        self.container.relative_path = relative_path
        self.container.marker_present = fixture.case == "existing"
        return self

    def observe_existing(self) -> Self:
        if self.container.marker_present is not True:
            raise AssertionError("skip needs completed marker observation")
        self.container.output = AlreadyRecorded()
        return self

    def defer(self, *, error: Exception, reporter: Reporter) -> Self:
        if self.container.stage is None:
            raise AssertionError("deferred boot needs attempted stage")
        failure = Failure(self.container.stage, type(error).__name__)
        reporter.deferred(failure, cause=error)
        self.container.output = Deferred(failure)
        return self

    def prepare_marker(self, *, now: Callable[[], datetime]) -> Self:
        if self.container.completed_stage != "environment" or self.container.experience_id is None:
            raise AssertionError("attempted stage is not completed installation")
        self.container.marker = Marker(self.container.experience_id, now())
        return self

    def publish_marker(self, *, store: FileStore) -> Self:
        fixture = self.container.fixture
        if fixture is None or self.container.marker is None or self.container.relative_path is None:
            raise RuntimeError("publication needs prepared marker/path")
        assert self.container.marker == Marker(ExperienceId("before_the_war"), fixture.instant)
        assert store.root == fixture.root
        fixture.calls.append("publish")
        status = (
            PublicationStatus.NOT_PUBLISHED
            if fixture.case == "not_published"
            else PublicationStatus.PUBLISHED_NOT_DURABLE
            if fixture.case == "not_durable"
            else PublicationStatus.DURABLE
        )
        self.container.receipt = WriteReceipt(
            store.root / self.container.relative_path, status, None
        )
        if fixture.case in {"not_published", "not_durable", "durable_error"}:
            fixture.write_error = AtomicWriteError(self.container.receipt, "synthetic_marker")
            raise fixture.write_error
        return self

    def materialize(self) -> Output:
        fixture = self.container.fixture
        if fixture is None:
            raise RuntimeError("missing boot fixture")
        fixture.calls.append("output")
        if fixture.case == "result_error":
            fixture.terminal_error = RuntimeError("synthetic output failure")
            raise fixture.terminal_error
        if self.container.output is not None:
            return self.container.output
        if self.container.marker is None or self.container.receipt is None:
            raise RuntimeError("success requires marker and receipt")
        if self.container.receipt.status is not PublicationStatus.DURABLE:
            raise AssertionError("non-durable marker cannot produce Applied")
        return Applied(self.container.marker, self.container.receipt.status)


@pytest.mark.parametrize(
    "case",
    [
        "existing",
        "success",
        "read_error",
        "hub_sync",
        "activation",
        "environment",
        "report_error",
        "not_published",
        "not_durable",
        "durable_error",
        "result_error",
    ],
)
def test_actual_boot_sequence_keeps_installation_and_marker_failures_distinct(
    case: Case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = Fixture(tmp_path, case)
    pipe = SimulatedBoot()
    pipe.container.fixture = fixture

    def factory(initial: Path) -> Pipe:
        pipe.container.input = initial
        return pipe

    monkeypatch.setattr(Pipe, "get", staticmethod(factory))

    def invoke() -> Output:
        return run(FileStore(tmp_path), installer=fixture, reporter=fixture, now=fixture.now)

    if case in {"read_error", "report_error"}:
        with pytest.raises(OSError):
            invoke()
        assert fixture.calls == (["read"] if case == "read_error" else ["read", "hub_sync", "warn"])
    elif case in {"not_published", "not_durable", "durable_error"}:
        with pytest.raises(AtomicWriteError) as write:
            invoke()
        assert write.value is fixture.write_error
        assert write.value.receipt is pipe.container.receipt
        assert write.value.receipt.published == (case != "not_published")
        assert write.value.receipt.durable == (case == "durable_error")
        assert fixture.calls == [
            "read",
            "hub_sync",
            "activate:before_the_war",
            "environment",
            "clock",
            "publish",
        ]
        assert fixture.failures == []
    elif case == "result_error":
        with pytest.raises(BootstrapResultError) as result:
            invoke()
        assert result.value.receipt is pipe.container.receipt
        assert result.value.receipt.status is PublicationStatus.DURABLE
        assert result.value.__cause__ is fixture.terminal_error
        assert fixture.calls.count("publish") == 1
        assert fixture.calls.count("hub_sync") == 1
        assert fixture.failures == []
    else:
        output = invoke()
        if case == "existing":
            assert output == AlreadyRecorded()
            assert fixture.calls == ["read", "output"]
        elif case == "success":
            assert output == Applied(
                Marker(ExperienceId("before_the_war"), fixture.instant), PublicationStatus.DURABLE
            )
            assert fixture.calls == [
                "read",
                "hub_sync",
                "activate:before_the_war",
                "environment",
                "clock",
                "publish",
                "output",
            ]
        else:
            assert case == "hub_sync" or case == "activation" or case == "environment"
            assert isinstance(output, Deferred)
            assert output.failure == Failure(case, "ValueError")
            assert fixture.failures == [output.failure]
            assert isinstance(fixture.reported_cause, ValueError)
            completed: Stage | None = (
                None if case == "hub_sync" else "hub_sync" if case == "activation" else "activation"
            )
            assert pipe.container.completed_stage == completed
            assert "synthetic-private-token" not in repr(output)
            assert "publish" not in fixture.calls
            assert "clock" not in fixture.calls
            assert fixture.calls[-2:] == ["warn", "output"]
    assert list(tmp_path.iterdir()) == []


def test_failed_activation_cannot_be_mistaken_for_a_completed_stage(tmp_path: Path) -> None:
    fixture = Fixture(tmp_path, "activation")
    pipe = Pipe.get(tmp_path)
    # Valid mid-pipeline fixture: the owner has observed an absent completion sentinel.
    pipe.container.marker_present = False
    pipe.sync_hub(installer=fixture, force=True)
    with pytest.raises(ValueError):
        pipe.activate(installer=fixture, experience_id=ExperienceId("before_the_war"))
    assert pipe.container.stage == "activation"
    assert pipe.container.completed_stage == "hub_sync"
    with pytest.raises(RuntimeError, match="must follow Experience activation"):
        pipe.rebuild_environment(installer=fixture)
    assert fixture.calls == ["hub_sync", "activate:before_the_war"]
