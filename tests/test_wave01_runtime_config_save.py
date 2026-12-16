"""Production save methods, typed child boundaries, and exclusively temporary storage."""

from _thread import RLock
from copy import deepcopy
from dataclasses import dataclass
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
from backend_logic.runtime.config.decode import run as decoding
from backend_logic.runtime.config.encode import run as encoding
from backend_logic.runtime.config.encode.contracts import PrivateConfigDocument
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
from backend_logic.runtime.config.save.contracts import ConfigResultError
from backend_logic.runtime.config.save.pipeline import Pipe
from backend_logic.runtime.config.save.run import run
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

    def snapshot(self) -> Self:
        return deepcopy(self)

    def encode_fields(self) -> dict[str, JsonValue]:
        return {"thinking_enabled": self.thinking_enabled}


def configuration() -> Configuration:
    name = ProviderId("fixture")
    record = ProviderRecord(
        name,
        ProviderSettings(
            "https://fixture.invalid",
            "synthetic-model",
            TokenCount(8000),
            TokenCount(1000),
            TokenCount(500),
            WordCount(90),
            SentenceCount(4),
            TokenCount(700),
            TimeoutSeconds(30.0),
        ),
        {SecretName("api_key"): Secret("synthetic-private-key")},
        Extension(),
    )
    return Configuration(
        2,
        ApplicationSettings(
            "Português",
            CompactionPolicy(RecentTurnCount(200), False, ThresholdPercent(80)),
            AutoEventPolicy(True, Probability(0.05), Probability(0.12), Probability(0.85)),
            AutonomousBeatLimit(6),
            StoryDirection(False, True),
        ),
        name,
        {name: record},
    )


def document() -> PrivateConfigDocument:
    # Explicit source-shaped codec oracle, not a second production encoder.
    return PrivateConfigDocument(
        {
            "schema_version": 2,
            "active_provider": "fixture",
            "language": "Português",
            "compaction_keep_recent_turns": 200,
            "automatic_compaction_enabled": False,
            "automatic_compaction_threshold_percent": 80,
            "auto_event_enabled": True,
            "auto_event_base_probability": 0.05,
            "auto_event_growth_per_quiet_turn": 0.12,
            "auto_event_max_probability": 0.85,
            "autonomous_burst_max_beats": 6,
            "roteiro_enabled": False,
            "character_roteiro_alignment_enabled": True,
            "providers": {
                "fixture": {
                    "api_base": "https://fixture.invalid",
                    "model": "synthetic-model",
                    "context_max": 8000,
                    "max_tokens_narrator": 1000,
                    "max_tokens_character": 500,
                    "narrator_min_words": 90,
                    "character_max_sentences": 4,
                    "summarizer_max_tokens": 700,
                    "llm_timeout_seconds": 30.0,
                    "thinking_enabled": False,
                    "api_key": "synthetic-private-key",
                }
            },
        }
    )


def available_to_other_thread(lock: RLock) -> bool:
    acquired: list[bool] = []

    def probe() -> None:
        got = lock.acquire(blocking=False)
        acquired.append(got)
        if got:
            lock.release()

    thread = Thread(target=probe)
    thread.start()
    thread.join(timeout=2)
    assert not thread.is_alive()
    return acquired == [True]


class ObservedStore(FileStore):
    def __init__(self, root: Path, lock: RLock) -> None:
        super().__init__(root)
        self.lock = lock
        self.writes = 0
        self.failure: AtomicWriteError | None = None
        self.returned_receipt: WriteReceipt | None = None

    def write_json(self, relative: str, value: JsonValue) -> WriteReceipt:
        assert not available_to_other_thread(self.lock)
        assert relative == "config.json"
        assert value == document()
        self.writes += 1
        if self.failure is not None:
            raise self.failure
        if self.returned_receipt is not None:
            return self.returned_receipt
        self.returned_receipt = super().write_json(relative, value)
        return self.returned_receipt


def install_children(
    monkeypatch: pytest.MonkeyPatch,
    lock: RLock,
    admitted: Configuration,
    encoded: PrivateConfigDocument,
    *,
    failure_at: Literal["decode", "encode"] | None = None,
) -> list[str]:
    events: list[str] = []

    def decode(initial: JsonValue, *, registry: Registry) -> Configuration:
        assert not available_to_other_thread(lock)
        assert initial == encoded
        assert registry.entries == ()
        events.append("decode")
        if failure_at == "decode":
            raise ValueError("synthetic admission rejection")
        return admitted

    def encode(initial: Configuration) -> PrivateConfigDocument:
        assert not available_to_other_thread(lock)
        assert initial is admitted
        events.append("encode")
        if failure_at == "encode":
            raise ValueError("synthetic codec rejection")
        return encoded

    monkeypatch.setattr(decoding, "run", decode)
    monkeypatch.setattr(encoding, "run", encode)
    return events


def test_real_save_run_writes_private_utf8_and_allows_reentrant_owner_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = RLock()
    store = ObservedStore(tmp_path, lock)
    admitted, encoded = configuration(), document()
    before = deepcopy(encoded)
    events = install_children(monkeypatch, lock, admitted, encoded)
    with lock:
        result = run(encoded, registry=Registry(()), store=store, lock=lock)
    assert events == ["decode", "encode"]
    assert available_to_other_thread(lock)
    assert store.writes == 1
    assert result.configuration is admitted
    assert result.publication is PublicationStatus.DURABLE
    assert result.receipt is store.returned_receipt
    assert result.receipt.path == tmp_path / "config.json"
    assert store.read_json("config.json") == before == encoded
    payload = store.read_bytes("config.json")
    assert result.receipt.size_bytes == len(payload)
    assert "Português".encode() in payload
    assert b"synthetic-private-key" in payload
    assert b"api_key_configured" not in payload
    assert payload.endswith(b"\n")


@pytest.mark.parametrize("failure_at", ["decode", "encode"])
def test_child_failure_does_not_touch_previous_file(
    failure_at: Literal["decode", "encode"], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = RLock()
    store = ObservedStore(tmp_path, lock)
    previous = b"previous config bytes\n"
    store.write_bytes("config.json", previous)
    admitted, encoded = configuration(), document()
    events = install_children(monkeypatch, lock, admitted, encoded, failure_at=failure_at)
    with pytest.raises(ValueError, match="synthetic"):
        run(encoded, registry=Registry(()), store=store, lock=lock)
    assert events == (["decode"] if failure_at == "decode" else ["decode", "encode"])
    assert store.writes == 0
    assert store.read_bytes("config.json") == previous
    assert available_to_other_thread(lock)


@pytest.mark.parametrize("status", list(PublicationStatus))
def test_atomic_failure_is_unchanged_and_never_retried(
    status: PublicationStatus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = RLock()
    store = ObservedStore(tmp_path, lock)
    store.failure = AtomicWriteError(WriteReceipt(tmp_path / "config.json", status, 42), "test")
    admitted, encoded = configuration(), document()
    install_children(monkeypatch, lock, admitted, encoded)
    with pytest.raises(AtomicWriteError) as failure:
        run(encoded, registry=Registry(()), store=store, lock=lock)
    assert failure.value is store.failure
    assert store.writes == 1
    assert available_to_other_thread(lock)


@pytest.mark.parametrize(
    "status", [PublicationStatus.NOT_PUBLISHED, PublicationStatus.PUBLISHED_NOT_DURABLE]
)
def test_partial_return_preserves_receipt_in_terminal_error(
    status: PublicationStatus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = RLock()
    store = ObservedStore(tmp_path, lock)
    store.returned_receipt = WriteReceipt(tmp_path / "config.json", status, None)
    admitted, encoded = configuration(), document()
    install_children(monkeypatch, lock, admitted, encoded)
    with pytest.raises(ConfigResultError) as failure:
        run(encoded, registry=Registry(()), store=store, lock=lock)
    assert failure.value.receipt is store.returned_receipt
    assert isinstance(failure.value.__cause__, RuntimeError)
    assert store.writes == 1
    assert available_to_other_thread(lock)


@pytest.mark.parametrize("failed", [False, True])
def test_commit_retains_receipt_and_prevents_second_publication(
    failed: bool, tmp_path: Path
) -> None:
    lock = RLock()
    store = ObservedStore(tmp_path, lock)
    pipe = Pipe.get(document())
    pipe.container.configuration = configuration()
    pipe.container.document = document()
    if failed:
        store.failure = AtomicWriteError(
            WriteReceipt(tmp_path / "config.json", PublicationStatus.PUBLISHED_NOT_DURABLE, 17),
            "test",
        )
    with lock:
        if failed:
            with pytest.raises(AtomicWriteError) as failure:
                pipe.commit(store=store, relative_path="config.json")
            assert pipe.container.receipt is failure.value.receipt
        else:
            assert pipe.commit(store=store, relative_path="config.json") is pipe
            first = pipe.materialize()
            second = pipe.materialize()
            assert first.receipt is second.receipt is pipe.container.receipt
        with pytest.raises(RuntimeError, match="already been attempted"):
            pipe.commit(store=store, relative_path="config.json")
    assert store.writes == 1


@pytest.mark.parametrize("missing", ["configuration", "document"])
def test_commit_requires_both_admission_and_encoding(missing: str, tmp_path: Path) -> None:
    pipe = Pipe.get(None)
    if missing != "configuration":
        pipe.container.configuration = configuration()
    if missing != "document":
        pipe.container.document = document()
    with pytest.raises(RuntimeError, match="requires admitted configuration and document"):
        pipe.commit(store=FileStore(tmp_path), relative_path="config.json")
    assert not (tmp_path / "config.json").exists()
    assert pipe.container.receipt is None


@pytest.mark.parametrize("missing", ["configuration", "receipt"])
def test_materialize_requires_admission_and_publication(missing: str, tmp_path: Path) -> None:
    pipe = Pipe.get(None)
    if missing != "configuration":
        pipe.container.configuration = configuration()
    if missing != "receipt":
        pipe.container.receipt = WriteReceipt(
            tmp_path / "config.json", PublicationStatus.DURABLE, 1
        )
    with pytest.raises(RuntimeError, match="requires admitted configuration and receipt"):
        pipe.materialize()
