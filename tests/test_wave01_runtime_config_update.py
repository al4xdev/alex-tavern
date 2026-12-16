"""Production update pipe/run; only child operations are replaced with typed fakes."""

from _thread import RLock
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Thread
from typing import Literal, Self

import pytest

from backend_logic.runtime.config.application.contracts import (
    ApplicationSettings,
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    Probability,
    RecentTurnCount,
    StoryDirection,
    ThresholdPercent,
)
from backend_logic.runtime.config.contracts import Configuration
from backend_logic.runtime.config.load import run as loading
from backend_logic.runtime.config.load.contracts import Created, Existing
from backend_logic.runtime.config.load.contracts import Output as Loaded
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderRecord,
    ProviderSettings,
    Registry,
    Secret,
    SecretName,
    SentenceCount,
    TimeoutSeconds,
    TokenCount,
    WordCount,
)
from backend_logic.runtime.config.save import run as saving
from backend_logic.runtime.config.save.contracts import ConfigResultError
from backend_logic.runtime.config.save.contracts import Output as Saved
from backend_logic.runtime.config.update.contracts import UpdateError
from backend_logic.runtime.config.update.merge import run as merging
from backend_logic.runtime.config.update.merge.contracts import Input as MergeInput
from backend_logic.runtime.config.update.merge.contracts import UpdateCandidate
from backend_logic.runtime.config.update.pipeline import Pipe
from backend_logic.runtime.config.update.run import run
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)


@dataclass
class Extension:
    thinking_enabled: bool = False

    def encode_fields(self) -> dict[str, JsonValue]:
        return {"thinking_enabled": self.thinking_enabled}

    def snapshot(self) -> Self:
        return replace(self)


def configuration(language: str) -> Configuration:
    provider = ProviderId("fixture")
    return Configuration(
        2,
        ApplicationSettings(
            language,
            CompactionPolicy(RecentTurnCount(200), False, ThresholdPercent(80)),
            AutoEventPolicy(True, Probability(0.05), Probability(0.12), Probability(0.85)),
            AutonomousBeatLimit(6),
            StoryDirection(False, False),
        ),
        provider,
        {
            provider: ProviderRecord(
                provider,
                ProviderSettings(
                    "https://fixture.invalid",
                    "fixture-model",
                    TokenCount(4096),
                    TokenCount(512),
                    TokenCount(256),
                    WordCount(30),
                    SentenceCount(4),
                    TokenCount(512),
                    TimeoutSeconds(30.0),
                ),
                {SecretName("api_key"): Secret("synthetic-private-key")},
                Extension(),
            )
        },
    )


def other_thread_can_acquire(lock: RLock) -> bool:
    outcomes: list[bool] = []

    def attempt() -> None:
        acquired = lock.acquire(blocking=False)
        outcomes.append(acquired)
        if acquired:
            lock.release()

    thread = Thread(target=attempt)
    thread.start()
    thread.join()
    return outcomes == [True]


@dataclass
class Children:
    store: FileStore
    registry: Registry
    lock: RLock
    loaded: Loaded
    saved: Saved
    submission: dict[str, JsonValue]
    candidate: UpdateCandidate
    failure_stage: Literal["load", "merge", "save"] | None = None
    failure: Exception | None = None
    calls: list[str] = field(default_factory=list)

    def observe(self, stage: Literal["load", "merge", "save"]) -> None:
        self.calls.append(stage)
        assert not other_thread_can_acquire(self.lock)
        if self.failure_stage == stage:
            assert self.failure is not None
            raise self.failure

    def load(self, initial: FileStore, *, registry: Registry, lock: RLock) -> Loaded:
        assert initial is self.store and registry is self.registry and lock is self.lock
        self.observe("load")
        return self.loaded

    def merge(self, initial: MergeInput, *, registry: Registry) -> UpdateCandidate:
        assert initial.current is self.loaded.configuration
        assert initial.submission is self.submission and registry is self.registry
        self.observe("merge")
        return self.candidate

    def save(
        self, initial: JsonValue, *, registry: Registry, store: FileStore, lock: RLock
    ) -> Saved:
        assert initial is self.candidate
        assert store is self.store and registry is self.registry and lock is self.lock
        self.observe("save")
        return self.saved

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(loading, "run", self.load)
        monkeypatch.setattr(merging, "run", self.merge)
        monkeypatch.setattr(saving, "run", self.save)


def children(tmp_path: Path, *, created: bool) -> Children:
    receipt = WriteReceipt(tmp_path / "config.json", PublicationStatus.DURABLE, 357)
    current = configuration("Portuguese")
    loaded: Loaded = (
        Created(current, PublicationStatus.DURABLE, replace(receipt, size_bytes=340))
        if created
        else Existing(current)
    )
    return Children(
        FileStore(tmp_path),
        Registry(()),
        RLock(),
        loaded,
        Saved(configuration("Spanish"), PublicationStatus.DURABLE, receipt),
        {"language": "Spanish", "schema_version": 999},
        UpdateCandidate({"language": "Spanish", "schema_version": 2}),
    )


@pytest.mark.parametrize("created", [False, True])
def test_real_run_returns_saved_config_and_distinct_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, created: bool
) -> None:
    fake = children(tmp_path, created=created)
    fake.install(monkeypatch)
    # The owner can already hold this same reentrant lock.
    with fake.lock:
        output = run(fake.submission, store=fake.store, registry=fake.registry, lock=fake.lock)
    assert fake.calls == ["load", "merge", "save"]
    assert output.configuration is fake.saved.configuration
    assert output.configuration.application.language == "Spanish"
    assert fake.loaded.configuration.application.language == "Portuguese"
    assert output.publication is PublicationStatus.DURABLE
    assert output.receipt is fake.saved.receipt
    if isinstance(fake.loaded, Created):
        assert output.creation_receipt is fake.loaded.receipt
        assert output.creation_receipt is not output.receipt
    else:
        assert output.creation_receipt is None
    assert fake.submission == {"language": "Spanish", "schema_version": 999}
    assert other_thread_can_acquire(fake.lock)


@pytest.mark.parametrize("status", list(PublicationStatus))
@pytest.mark.parametrize("stage", ["load", "save"])
def test_child_write_failure_retains_exact_receipts_without_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: PublicationStatus,
    stage: Literal["load", "save"],
) -> None:
    fake = children(tmp_path, created=True)
    receipt = replace(fake.saved.receipt, status=status)
    failure = AtomicWriteError(receipt, "synthetic-phase")
    fake.failure_stage, fake.failure = stage, failure
    fake.install(monkeypatch)
    with pytest.raises(UpdateError) as caught:
        run(fake.submission, store=fake.store, registry=fake.registry, lock=fake.lock)
    error = caught.value
    assert error.__cause__ is failure and error.stage == stage
    if stage == "load":
        assert error.completed is None
        assert error.effects.creation is receipt and error.effects.replacement is None
        assert fake.calls == ["load"]
    else:
        assert isinstance(fake.loaded, Created)
        assert error.completed == "merge"
        assert error.effects.creation is fake.loaded.receipt
        assert error.effects.replacement is receipt
        assert fake.calls == ["load", "merge", "save"]
    assert other_thread_can_acquire(fake.lock)


@pytest.mark.parametrize("terminal_child_failure", [False, True])
def test_failure_after_creation_preserves_known_effects_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, terminal_child_failure: bool
) -> None:
    fake = children(tmp_path, created=True)
    failure: Exception = (
        ConfigResultError(fake.saved.receipt)
        if terminal_child_failure
        else ValueError("synthetic-private-key")
    )
    fake.failure_stage = "save" if terminal_child_failure else "merge"
    fake.failure = failure
    fake.install(monkeypatch)
    with pytest.raises(UpdateError) as caught:
        run(fake.submission, store=fake.store, registry=fake.registry, lock=fake.lock)
    error = caught.value
    assert error.__cause__ is failure
    assert error.stage == fake.failure_stage
    assert error.completed == ("merge" if terminal_child_failure else "load")
    assert isinstance(fake.loaded, Created)
    assert error.effects.creation is fake.loaded.receipt
    assert error.effects.replacement is (fake.saved.receipt if terminal_child_failure else None)
    assert "synthetic-private-key" not in str(error)
    assert fake.calls == (
        ["load", "merge", "save"] if terminal_child_failure else ["load", "merge"]
    )
    assert other_thread_can_acquire(fake.lock)


@pytest.mark.parametrize(
    "defect", ["incomplete", "missing_saved", "missing_receipt", "equal_copy", "not_durable"]
)
def test_materialize_rejects_incomplete_or_inconsistent_segment(
    tmp_path: Path,
    defect: Literal["incomplete", "missing_saved", "missing_receipt", "equal_copy", "not_durable"],
) -> None:
    fake = children(tmp_path, created=False)
    pipe = Pipe.get(fake.submission)
    pipe.container.completed = "save"
    pipe.container.saved = fake.saved
    pipe.container.replacement_receipt = fake.saved.receipt
    if defect == "incomplete":
        pipe.container.completed = "merge"
    elif defect == "missing_saved":
        pipe.container.saved = None
    elif defect == "missing_receipt":
        pipe.container.replacement_receipt = None
    elif defect == "equal_copy":
        pipe.container.replacement_receipt = replace(fake.saved.receipt)
    else:
        fake.saved.receipt = replace(
            fake.saved.receipt, status=PublicationStatus.PUBLISHED_NOT_DURABLE
        )
        pipe.container.replacement_receipt = fake.saved.receipt
    with pytest.raises(RuntimeError, match="config update result requires"):
        pipe.materialize()
    assert pipe.container.saved is (None if defect == "missing_saved" else fake.saved)


def test_real_terminal_failure_retains_both_effects_and_does_not_repeat_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = children(tmp_path, created=True)
    # Broken child contract: a nominal success whose receipt denies durability.
    fake.saved.receipt = replace(fake.saved.receipt, status=PublicationStatus.NOT_PUBLISHED)
    fake.install(monkeypatch)
    with pytest.raises(UpdateError) as caught:
        run(fake.submission, store=fake.store, registry=fake.registry, lock=fake.lock)
    error = caught.value
    assert error.stage == "result" and error.completed == "save"
    assert isinstance(error.__cause__, RuntimeError)
    assert isinstance(fake.loaded, Created)
    assert error.effects.creation is fake.loaded.receipt
    assert error.effects.replacement is fake.saved.receipt
    assert fake.calls == ["load", "merge", "save"]
    assert other_thread_can_acquire(fake.lock)


def test_materialize_is_repeatable_without_republishing(tmp_path: Path) -> None:
    fake = children(tmp_path, created=True)
    pipe = Pipe.get(fake.submission)
    pipe.container.completed = "save"
    pipe.container.saved = fake.saved
    pipe.container.replacement_receipt = fake.saved.receipt
    assert isinstance(fake.loaded, Created)
    pipe.container.creation_receipt = fake.loaded.receipt
    first, second = pipe.materialize(), pipe.materialize()
    assert first == second
    assert second.receipt is first.receipt is fake.saved.receipt
    assert second.configuration is first.configuration is fake.saved.configuration
    assert second.creation_receipt is fake.loaded.receipt
