"""Real load leaves and composition; only child processes use typed finite fakes."""

from _thread import RLock
from copy import deepcopy
from pathlib import Path
from typing import Literal

import pytest
from test_config_decode_connections import make_spec
from test_config_load_connections import distribution_settings
from test_config_save_connections import other_thread_can_acquire

from backend_logic.runtime.config.contracts import ConfigError, Configuration
from backend_logic.runtime.config.decode import run as decoding
from backend_logic.runtime.config.defaults import run as defaults_module
from backend_logic.runtime.config.defaults.contracts import DefaultCandidate
from backend_logic.runtime.config.load.contracts import Created, Existing, Found, Missing
from backend_logic.runtime.config.load.pipeline import Pipe
from backend_logic.runtime.config.load.run import run
from backend_logic.runtime.config.providers.contracts import ProviderId, ProviderRecord, Registry
from backend_logic.runtime.config.save import run as saving
from backend_logic.runtime.config.save.contracts import ConfigResultError
from backend_logic.runtime.config.save.contracts import Output as Saved
from backend_logic.storage.files import (
    AtomicWriteError,
    FileStore,
    JsonValue,
    PublicationStatus,
    WriteReceipt,
)


def configuration() -> Configuration:
    spec = make_spec(ProviderId("llama_cpp"), cloud=False, number=1, events=[])
    record = ProviderRecord(spec.name, spec.common, {}, spec.extension)
    return Configuration(2, distribution_settings(), spec.name, {spec.name: record})


class ObservedStore(FileStore):
    def __init__(self, root: Path, lock: RLock) -> None:
        super().__init__(root)
        self.lock = lock
        self.reads = 0
        self.failure: OSError | None = None

    def read_json(self, relative: str) -> JsonValue:
        assert relative == "config.json"
        assert not other_thread_can_acquire(self.lock)
        self.reads += 1
        if self.failure is not None:
            raise self.failure
        return super().read_json(relative)


@pytest.mark.parametrize("present", [True, False])
def test_real_run_preserves_configuration_and_exact_receipt(
    present: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = RLock()
    store = ObservedStore(tmp_path, lock)
    expected = configuration()
    registry = Registry(())
    document: dict[str, JsonValue] = {"fixture": "existing" if present else "created"}
    candidate = DefaultCandidate(document)
    events: list[str] = []
    receipts: list[WriteReceipt] = []
    if present:
        store.write_json("config.json", document)
    before = store.read_bytes("config.json") if present else None

    def decode(initial: JsonValue, *, registry: Registry) -> Configuration:
        assert registry.entries == ()
        assert initial == document
        assert not other_thread_can_acquire(lock)
        events.append("decode")
        return expected

    def defaults(initial: Registry) -> DefaultCandidate:
        assert initial is registry
        assert not other_thread_can_acquire(lock)
        events.append("defaults")
        return candidate

    def save(initial: JsonValue, *, registry: Registry, store: FileStore, lock: RLock) -> Saved:
        assert registry.entries == ()
        assert initial is candidate
        assert not other_thread_can_acquire(lock)
        events.append("save")
        receipt = store.write_json("config.json", initial)
        receipts.append(receipt)
        return Saved(expected, PublicationStatus.DURABLE, receipt)

    monkeypatch.setattr(decoding, "run", decode)
    monkeypatch.setattr(defaults_module, "run", defaults)
    monkeypatch.setattr(saving, "run", save)
    result = run(store, registry=registry, lock=lock)
    assert result.configuration is expected
    assert store.reads == 1
    assert other_thread_can_acquire(lock)
    if present:
        assert isinstance(result, Existing)
        assert events == ["decode"]
        assert receipts == []
        assert store.read_bytes("config.json") == before
    else:
        assert isinstance(result, Created)
        assert events == ["defaults", "save"]
        assert result.receipt is receipts[0]
        assert result.publication is result.receipt.status is PublicationStatus.DURABLE
        assert FileStore.read_json(store, "config.json") == document


@pytest.mark.parametrize("case", ["null", "corrupt", "io_error", "symlink"])
def test_read_failures_never_create_defaults(
    case: Literal["null", "corrupt", "io_error", "symlink"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock = RLock()
    store = ObservedStore(tmp_path, lock)
    registry = Registry(())
    events: list[str] = []
    if case == "symlink":
        (tmp_path / "target.json").write_text("{}", encoding="utf-8")
        (tmp_path / "config.json").symlink_to(tmp_path / "target.json")
    else:
        store.write_bytes("config.json", b"{broken" if case == "corrupt" else b"null")
    if case == "io_error":
        store.failure = PermissionError("synthetic read failure")

    def reject(initial: JsonValue, *, registry: Registry) -> Configuration:
        assert initial is None
        events.append("decode-null")
        raise ConfigError("invalid_document")

    def forbidden(initial: Registry) -> DefaultCandidate:
        raise AssertionError("invalid existing data cannot use defaults")

    monkeypatch.setattr(decoding, "run", reject)
    monkeypatch.setattr(defaults_module, "run", forbidden)
    with pytest.raises((ValueError, OSError)) as failure:
        run(store, registry=registry, lock=lock)
    if case == "io_error":
        assert failure.value is store.failure
    assert events == (["decode-null"] if case == "null" else [])
    assert store.reads == 1
    assert other_thread_can_acquire(lock)
    if case == "symlink":
        assert (tmp_path / "config.json").is_symlink()
        assert (tmp_path / "target.json").read_text(encoding="utf-8") == "{}"
    else:
        assert store.read_bytes("config.json") == (b"{broken" if case == "corrupt" else b"null")


def test_read_distinguishes_null_and_absence_without_mutating_other_state(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    pipe = Pipe.get(store)
    assert pipe.read_current(relative_path="config.json") is pipe
    assert isinstance(pipe.container.read, Missing)
    assert pipe.container.configuration is None
    store.write_json("config.json", None)
    assert pipe.read_current(relative_path="config.json") is pipe
    assert isinstance(pipe.container.read, Found)
    assert pipe.container.read.document is None
    assert pipe.container.defaults is None
    assert pipe.container.created is None
    with pytest.raises(RuntimeError, match="requires store"):
        Pipe().read_current(relative_path="config.json")


@pytest.mark.parametrize("status", list(PublicationStatus))
def test_save_failure_propagates_exact_receipt_without_retry(
    status: PublicationStatus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path)
    lock = RLock()
    candidate = DefaultCandidate({"fixture": "defaults"})
    receipt = WriteReceipt(tmp_path / "config.json", status, 24)
    failure = AtomicWriteError(receipt, "synthetic")
    events: list[str] = []

    def defaults(initial: Registry) -> DefaultCandidate:
        events.append("defaults")
        return candidate

    def save(initial: JsonValue, *, registry: Registry, store: FileStore, lock: RLock) -> Saved:
        assert initial is candidate
        events.append("save")
        raise failure

    monkeypatch.setattr(defaults_module, "run", defaults)
    monkeypatch.setattr(saving, "run", save)
    with pytest.raises(AtomicWriteError) as observed:
        run(store, registry=Registry(()), lock=lock)
    assert observed.value is failure
    assert observed.value.receipt is receipt
    assert events == ["defaults", "save"]
    assert other_thread_can_acquire(lock)


@pytest.mark.parametrize(
    "case", ["no_read", "no_config", "no_save", "existing_with_save", "wrong_config", "partial"]
)
def test_materialize_rejects_incomplete_or_inconsistent_state(
    case: Literal[
        "no_read", "no_config", "no_save", "existing_with_save", "wrong_config", "partial"
    ],
    tmp_path: Path,
) -> None:
    pipe = Pipe.get(FileStore(tmp_path))
    expected = configuration()
    pipe.container.read = Missing()
    pipe.container.configuration = expected
    receipt = WriteReceipt(tmp_path / "config.json", PublicationStatus.DURABLE, 24)
    pipe.container.created = Saved(expected, PublicationStatus.DURABLE, receipt)
    if case == "no_read":
        pipe.container.read = None
    elif case == "no_config":
        pipe.container.configuration = None
    elif case == "no_save":
        pipe.container.created = None
    elif case == "existing_with_save":
        pipe.container.read = Found({})
    elif case == "wrong_config":
        pipe.container.configuration = deepcopy(expected)
    else:
        pipe.container.created.receipt = WriteReceipt(
            receipt.path, PublicationStatus.PUBLISHED_NOT_DURABLE, receipt.size_bytes
        )
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_terminal_failure_preserves_child_receipt_without_republishing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = configuration()
    receipt = WriteReceipt(tmp_path / "config.json", PublicationStatus.PUBLISHED_NOT_DURABLE, 24)
    events: list[str] = []

    def defaults(initial: Registry) -> DefaultCandidate:
        return DefaultCandidate({"fixture": "defaults"})

    def save(initial: JsonValue, *, registry: Registry, store: FileStore, lock: RLock) -> Saved:
        events.append("save")
        # Deliberately inconsistent child output: the real load terminal must reject it.
        return Saved(expected, PublicationStatus.DURABLE, receipt)

    monkeypatch.setattr(defaults_module, "run", defaults)
    monkeypatch.setattr(saving, "run", save)
    with pytest.raises(ConfigResultError) as failure:
        run(FileStore(tmp_path), registry=Registry(()), lock=RLock())
    assert failure.value.receipt is receipt
    assert isinstance(failure.value.__cause__, RuntimeError)
    assert events == ["save"]
