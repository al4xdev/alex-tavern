import asyncio
import os
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Literal

import pytest
from session_state_fakes import install_decoder
from turn_publication_fakes import install_encoders, publication_case

from backend_logic.sessions.publish.contracts import Input as PublishInput
from backend_logic.sessions.publish.contracts import (
    KnownWrite,
    NotAttempted,
    PublicationError,
    UncertainWrite,
)
from backend_logic.sessions.publish.pipeline import Pipe as FrontierPipe
from backend_logic.sessions.state.read import run as reading
from backend_logic.sessions.state.wire.state import decode_state
from backend_logic.sessions.turn.publish import run as publishing
from backend_logic.sessions.turn.publish.pipeline import Pipe
from backend_logic.storage.files import FileStore, PublicationStatus, WriteReceipt
from backend_logic.storage.locks import LockRegistry


class RecordingStore(FileStore):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.writes: list[str] = []

    def write_bytes(self, relative: str, payload: bytes) -> WriteReceipt:
        self.writes.append(relative)
        return super().write_bytes(relative, payload)


@pytest.mark.parametrize("compacted", [False, True])
@pytest.mark.asyncio
async def test_whole_input_publishes_once_then_real_reader_loads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    compacted: bool,
) -> None:
    fixture = publication_case("pubA" if compacted else "pubB", compacted=compacted)
    identity = fixture.initial.candidate.session_id
    original = deepcopy(fixture.initial)
    store = RecordingStore(tmp_path)
    locks = LockRegistry()
    install_encoders(monkeypatch, fixture, locks)
    async with locks.session(identity):
        result = publishing.run(fixture.initial, store=store)
    assert fixture.initial == original
    assert result.state == fixture.published.state
    assert isinstance(result.report.state, KnownWrite)
    assert result.report.state.receipt.status is PublicationStatus.DURABLE
    expected_paths = [f"sessions/{identity}/state.json"]
    if compacted:
        expected_paths.insert(0, f"sessions/{identity}/backups/compaction.c000001.json")
        assert isinstance(result.report.checkpoint, KnownWrite)
        assert store.read_json(expected_paths[0]) == fixture.checkpoint_document
    else:
        assert isinstance(result.report.checkpoint, NotAttempted)
    assert store.writes == expected_paths
    assert store.read_json(expected_paths[-1]) == fixture.published.document
    entered = asyncio.Event()
    install_decoder(monkeypatch, (fixture.published,), locks, entered)
    loaded = await reading.run(identity, store=store, locks=locks)
    assert entered.is_set() and loaded.state == fixture.published.state
    owned = [item for item in result.state.history.inputs if item.turn_number == 3]
    assert len(owned) == 1 and len(owned[0].records) == 2
    assert owned[0].before == fixture.initial.anchor
    assert result.state.revision == 4


@pytest.mark.parametrize("fault", [1, 2, 3, 4, 5])
@pytest.mark.asyncio
async def test_checkpoint_survives_real_atomic_write_failure_states(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: int,
) -> None:
    fixture = publication_case("pub", compacted=True)
    store = RecordingStore(tmp_path)
    store.write_json("sessions/pub/state.json", fixture.before_document)
    store.path("sessions/pub/backups").mkdir()
    store.writes.clear()
    locks = LockRegistry()
    install_encoders(monkeypatch, fixture, locks)
    real_fsync = os.fsync
    real_close = os.close
    syncs = 0
    closes = 0

    def fail_sync(fd: int) -> None:
        nonlocal syncs
        syncs += 1
        if syncs == fault:
            raise OSError("synthetic fsync failure")
        real_fsync(fd)

    def fail_close(fd: int) -> None:
        nonlocal closes
        closes += 1
        real_close(fd)
        if fault == 5 and closes == 2:
            raise OSError("synthetic close failure after durable state")

    monkeypatch.setattr(os, "fsync", fail_sync)
    monkeypatch.setattr(os, "close", fail_close)
    async with locks.session(fixture.initial.candidate.session_id):
        with pytest.raises(PublicationError) as caught:
            publishing.run(fixture.initial, store=store)
    report = caught.value.report
    assert isinstance(report.checkpoint, KnownWrite)
    assert len(store.writes) == (1 if fault <= 2 else 2)
    if fault <= 2:
        assert isinstance(report.state, NotAttempted)
        assert report.phase == "checkpoint"
        assert report.checkpoint.receipt.status is (
            PublicationStatus.NOT_PUBLISHED
            if fault == 1
            else PublicationStatus.PUBLISHED_NOT_DURABLE
        )
    else:
        assert report.checkpoint.receipt.status is PublicationStatus.DURABLE
        assert isinstance(report.state, KnownWrite)
        assert report.phase == "state"
        assert (
            report.state.receipt.status
            is {
                3: PublicationStatus.NOT_PUBLISHED,
                4: PublicationStatus.PUBLISHED_NOT_DURABLE,
                5: PublicationStatus.DURABLE,
            }[fault]
        )
    assert store.path("sessions/pub/backups/compaction.c000001.json").exists() == (fault != 1)
    assert store.read_json("sessions/pub/state.json") == (
        fixture.published.document if fault >= 4 else fixture.before_document
    )


@pytest.mark.parametrize("invalid", ["revision", "anchor", "checkpoint", "missing-owned-input"])
@pytest.mark.asyncio
async def test_binding_failures_have_no_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    invalid: Literal["revision", "anchor", "checkpoint", "missing-owned-input"],
) -> None:
    fixture = publication_case("pub", compacted=True)
    locks = LockRegistry()
    install_encoders(monkeypatch, fixture, locks)
    initial = deepcopy(fixture.initial)
    if invalid == "revision":
        initial.candidate.revision += 1
    elif invalid == "anchor":
        initial.candidate.history.inputs[-1].before.narrative_tick += 1
    elif invalid == "checkpoint":
        initial.candidate.history.inputs[-1].automatic_compaction_checkpoint_id = None
    else:
        initial.candidate.history.inputs.pop()
    store = RecordingStore(tmp_path)
    async with locks.session(initial.candidate.session_id):
        with pytest.raises(PublicationError) as caught:
            publishing.run(initial, store=store)
    assert caught.value.report.phase == "binding"
    assert isinstance(caught.value.report.state, NotAttempted)
    assert isinstance(caught.value.__cause__, ValueError)
    assert isinstance(caught.value.report.checkpoint, NotAttempted)
    assert store.writes == []
    assert not store.path("sessions").exists()


@pytest.mark.asyncio
async def test_existing_checkpoint_is_not_overwritten_and_state_is_not_attempted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = publication_case("pub", compacted=True)
    store = RecordingStore(tmp_path)
    relative = "sessions/pub/backups/compaction.c000001.json"
    store.write_bytes(relative, b"already-owned checkpoint")
    store.writes.clear()
    locks = LockRegistry()
    install_encoders(monkeypatch, fixture, locks)
    async with locks.session(fixture.initial.candidate.session_id):
        with pytest.raises(PublicationError) as caught:
            publishing.run(fixture.initial, store=store)
    assert isinstance(caught.value.__cause__, FileExistsError)
    assert isinstance(caught.value.report.checkpoint, NotAttempted)
    assert isinstance(caught.value.report.state, NotAttempted)
    assert store.writes == []
    assert store.path(relative).read_bytes() == b"already-owned checkpoint"


def test_real_state_codec_publishes_and_terminal_cannot_claim_publication(
    tmp_path: Path,
) -> None:
    fixture = publication_case("pub", compacted=False)
    store = RecordingStore(tmp_path)
    with pytest.raises(RuntimeError, match="bound candidate"):
        Pipe.get(fixture.initial).publish(store=store)
    # No codec substitute: the schema35 record codec writes, the decoder reads it back.
    out = publishing.run(fixture.initial, store=store)
    assert out.report.phase == "materialize"
    assert store.writes == ["sessions/pub/state.json"]
    document = store.read_json("sessions/pub/state.json")
    assert decode_state(document, "state") == fixture.initial.candidate
    with pytest.raises(RuntimeError, match="durable state"):
        FrontierPipe.get(PublishInput(fixture.initial.candidate, None)).materialize()
    with pytest.raises(RuntimeError, match="durable state"):
        Pipe.get(fixture.initial).confirm_binding().materialize()
    with pytest.raises(PublicationError):
        publishing.run(replace(fixture.initial, base_revision=2), store=store)


@pytest.mark.parametrize("interrupt", [False, True])
@pytest.mark.asyncio
async def test_unreported_write_is_uncertain_and_cancellation_keeps_its_type(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupt: bool,
) -> None:
    fixture = publication_case("pub", compacted=True)
    locks = LockRegistry()
    install_encoders(monkeypatch, fixture, locks)
    failure = asyncio.CancelledError() if interrupt else RuntimeError("store lost its receipt")

    class UnreportedStore(RecordingStore):
        def write_bytes(self, relative: str, payload: bytes) -> WriteReceipt:
            receipt = super().write_bytes(relative, payload)
            if relative.endswith("/state.json"):
                raise failure
            return receipt

    store = UnreportedStore(tmp_path)
    async with locks.session(fixture.initial.candidate.session_id):
        if interrupt:
            with pytest.raises(asyncio.CancelledError) as cancelled:
                publishing.run(fixture.initial, store=store)
            assert cancelled.value is failure
            assert "do not replay" in cancelled.value.__notes__[0]
        else:
            with pytest.raises(PublicationError) as caught:
                publishing.run(fixture.initial, store=store)
            assert caught.value.__cause__ is failure
            assert isinstance(caught.value.report.state, UncertainWrite)
            assert isinstance(caught.value.report.checkpoint, KnownWrite)
    assert len(store.writes) == 2
    assert store.read_json("sessions/pub/state.json") == fixture.published.document
    assert store.read_json("sessions/pub/backups/compaction.c000001.json") == (
        fixture.checkpoint_document
    )
    assert not locks.session(fixture.initial.candidate.session_id).locked()


@pytest.mark.parametrize("compacted", [False, True])
async def test_admitted_recordless_input_publishes_real_group_and_loads_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    compacted: bool,
) -> None:
    # session-schema.md corrects source runner1424–1451/2282–2289/2329–2332:
    # accepted resolution may have no text, but still owns a complete input anchor.
    # Acceptance, global admission and counter advancement remain caller preconditions.
    fixture = publication_case("pub", compacted=compacted, recordless=True)
    store = RecordingStore(tmp_path)
    locks, entered = LockRegistry(), asyncio.Event()
    install_encoders(monkeypatch, fixture, locks)
    install_decoder(monkeypatch, (fixture.published,), locks, entered)
    async with locks.session("pub"):
        published = publishing.run(fixture.initial, store=store)
    paths = ["sessions/pub/state.json"]
    if compacted:
        paths.insert(0, "sessions/pub/backups/compaction.c000001.json")
        assert store.read_json(paths[0]) == fixture.checkpoint_document
        assert isinstance(published.report.checkpoint, KnownWrite)
    else:
        assert isinstance(published.report.checkpoint, NotAttempted)
    assert store.writes == paths
    assert store.read_json(paths[-1]) == fixture.published.document
    wire_history = fixture.published.document["history"]
    assert isinstance(wire_history, dict)
    wire_inputs = wire_history["inputs"]
    assert isinstance(wire_inputs, list) and isinstance(wire_inputs[-1], dict)
    assert wire_inputs[-1]["turn_number"] == 3
    assert wire_inputs[-1]["records"] == []
    assert wire_inputs[-1]["automatic_compaction_checkpoint_id"] == (
        "c000001" if compacted else None
    )
    loaded = await reading.run(fixture.initial.candidate.session_id, store=store, locks=locks)
    assert entered.is_set() and loaded.state == fixture.published.state
    assert loaded.state is not None
    assert loaded.state.history.current_turn_number == 3
    owned = loaded.state.history.inputs[-1]
    assert owned.records == [] and owned.before == fixture.initial.anchor
    assert loaded.state.revision == 4
    assert isinstance(published.report.state, KnownWrite)
    assert published.report.state.receipt.status is PublicationStatus.DURABLE
    assert not locks.session("pub").locked()
