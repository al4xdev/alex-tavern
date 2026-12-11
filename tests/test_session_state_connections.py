"""Real canonical-read/decode compositions; only unfinished schema admission is faked."""

import ast
import asyncio
import json
from pathlib import Path

import pytest
from session_state_fakes import case, install_decoder

from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.decode.pipeline import Pipe as DecodePipe
from backend_logic.sessions.state.read import run as reading
from backend_logic.sessions.state.read.pipeline import Pipe as ReadPipe
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry
from backend_logic.storage.paths import UnsafePathError
from backend_logic.world.characters.contracts import ActorId


async def test_real_runs_carry_private_state_without_presenting_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks, entered = FileStore(tmp_path), LockRegistry(), asyncio.Event()
    first, second = case("alpha", 3, "private-a"), case("beta", 8, "private-b")
    for sample in (first, second):
        store.write_json(f"sessions/{sample.state.session_id}/state.json", sample.document)
    install_decoder(monkeypatch, (first, second), locks, entered)
    alpha = await reading.run(SessionId("alpha"), store=store, locks=locks)
    beta = await reading.run(SessionId("beta"), store=store, locks=locks)
    assert alpha.state is not None and beta.state is not None
    assert (alpha.state.session_id, alpha.state.revision) == ("alpha", 3)
    assert (beta.state.session_id, beta.state.revision) == ("beta", 8)
    assert alpha.state.characters[ActorId("C1")].mind.knowledge == ["private-a"]
    assert beta.state.character_perspectives[ActorId("C1")].recent_memory == ["private-b"]
    assert alpha.state.history.inputs[0].before.bodies[ActorId("C1")].outfit == "coat"
    assert alpha.state.history.inputs[0].before.moods == {ActorId("C1"): "calm"}
    assert "private-a" not in repr(alpha)
    assert "private-a" not in repr(alpha.state)
    alpha.state.history.inputs[0].before.bodies[ActorId("C1")].outfit = "changed"
    alpha.state.characters[ActorId("C1")].mind.knowledge.clear()
    assert first.state.characters[ActorId("C1")].mind.knowledge == ["private-a"]
    assert first.state.history.inputs[0].before.bodies[ActorId("C1")].outfit == "coat"
    assert store.read_json("sessions/alpha/state.json") == first.document
    again = await reading.run(SessionId("alpha"), store=store, locks=locks)
    assert again.state is not None
    assert again.state.history.inputs[0].before.bodies[ActorId("C1")].outfit == "coat"
    assert entered.is_set()
    assert not locks.session("alpha").locked()
    assert not locks.session("beta").locked()


@pytest.mark.parametrize("persist_null", [False, True])
async def test_absence_is_completed_without_running_decoder(
    tmp_path: Path, persist_null: bool
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    if persist_null:
        store.write_json("sessions/alpha/state.json", None)
    result = await reading.run(SessionId("alpha"), store=store, locks=locks)
    assert result.state is None
    assert not locks.session("alpha").locked()
    if not persist_null:
        assert not (tmp_path / "sessions").exists()


async def test_real_codec_reads_the_persisted_document(tmp_path: Path) -> None:
    # No substitute: the actual schema36 record codec (sessions/state/wire) decodes it.
    store, locks = FileStore(tmp_path), LockRegistry()
    sample = case("alpha", 1, "private")
    store.write_json("sessions/alpha/state.json", sample.document)
    result = await reading.run(SessionId("alpha"), store=store, locks=locks)
    assert result.state == sample.state
    assert not locks.session("alpha").locked()


async def test_read_waits_for_mutation_lock_but_not_other_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks, entered = FileStore(tmp_path), LockRegistry(), asyncio.Event()
    alpha, beta = case("alpha", 2, "private-a"), case("beta", 5, "private-b")
    store.write_json("sessions/alpha/state.json", alpha.document)
    store.write_json("sessions/beta/state.json", beta.document)
    install_decoder(monkeypatch, (alpha, beta), locks, entered)
    async with locks.session("alpha"):
        pending = asyncio.create_task(reading.run(SessionId("alpha"), store=store, locks=locks))
        await asyncio.sleep(0)
        assert not pending.done() and not entered.is_set()
        other = await reading.run(SessionId("beta"), store=store, locks=locks)
        assert other.state is not None and other.state.revision == 5
        assert not pending.done()
    result = await pending
    assert result.state is not None and result.state.revision == 2
    assert not locks.session("alpha").locked()


async def test_waiting_cancellation_does_not_read_or_release_another_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks, entered = FileStore(tmp_path), LockRegistry(), asyncio.Event()
    sample = case("alpha", 2, "private")
    store.write_json("sessions/alpha/state.json", sample.document)
    install_decoder(monkeypatch, (sample,), locks, entered)
    async with locks.session("alpha"):
        pending = asyncio.create_task(reading.run(SessionId("alpha"), store=store, locks=locks))
        await asyncio.sleep(0)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert not entered.is_set()
        assert locks.session("alpha").locked()
    assert (await reading.run(SessionId("alpha"), store=store, locks=locks)).state is not None


async def test_identity_mismatch_never_redirects_or_renames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks, entered = FileStore(tmp_path), LockRegistry(), asyncio.Event()
    sample = case("alpha", 2, "private")
    store.write_json("sessions/beta/state.json", sample.document)
    install_decoder(monkeypatch, (sample,), locks, entered)
    with pytest.raises(ValueError, match="identity does not match"):
        await reading.run(SessionId("beta"), store=store, locks=locks)
    assert not locks.session("beta").locked()
    assert not (tmp_path / "sessions/alpha").exists()
    assert store.read_json("sessions/beta/state.json") == sample.document


@pytest.mark.parametrize("version", [1, 32, 33, 34, 36])
async def test_schema_rejection_precedes_unimplemented_policy_without_repair(
    tmp_path: Path, version: int
) -> None:
    # session-schema.md: reject incompatible versions before the unresolved codec.
    store, locks = FileStore(tmp_path), LockRegistry()
    rejected: dict[str, JsonValue] = {"schema_version": version}
    store.write_json("sessions/alpha/state.json", rejected)
    with pytest.raises(ValueError):
        await reading.run(SessionId("alpha"), store=store, locks=locks)
    assert store.read_json("sessions/alpha/state.json") == rejected
    assert not locks.session("alpha").locked()


async def test_invalid_json_is_not_absence_or_repaired(tmp_path: Path) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    store.write_bytes("sessions/alpha/state.json", b"{")
    with pytest.raises(json.JSONDecodeError):
        await reading.run(SessionId("alpha"), store=store, locks=locks)
    assert store.read_bytes("sessions/alpha/state.json") == b"{"
    assert not locks.session("alpha").locked()


async def test_identity_confinement_precedes_storage(tmp_path: Path) -> None:
    with pytest.raises(UnsafePathError):
        await reading.run(SessionId("../escape"), store=FileStore(tmp_path), locks=LockRegistry())
    assert not (tmp_path / "sessions").exists()


def test_empty_containers_and_materialization_guards() -> None:
    read_pipe, decode_pipe = ReadPipe(), DecodePipe()
    assert read_pipe.container.input is None and read_pipe.container.output is None
    assert decode_pipe.container.input is None and decode_pipe.container.state is None
    with pytest.raises(RuntimeError, match="completed"):
        read_pipe.materialize()
    with pytest.raises(RuntimeError, match="admitted state"):
        decode_pipe.materialize()
    with pytest.raises(RuntimeError, match="decoded state"):
        decode_pipe.confirm_identity()


def _record_fields(path: Path, name: str) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return {
                statement.target.id
                for statement in node.body
                if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
            }
    raise AssertionError(f"Missing declared record {name}")


def test_internal_grouping_retains_all_fixture_wire_fields() -> None:
    """Exact schema36 fixture keys per session-schema.md, not a general codec test."""
    root = Path(__file__).resolve().parents[1] / "backend_logic/sessions/state"
    sample = case("alpha", 2, "private")
    assert sample.state.schema_version == sample.document["schema_version"] == 36
    grouping = {
        "control": ("player",),
        "direction": ("roteiro",),
        "watcher": (
            "watcher_quiet_turns",
            "watcher_last_intervention_tick",
            "watcher_silence_spent",
        ),
    }
    represented = {
        wire
        for field in _record_fields(root / "contracts.py", "SessionState")
        for wire in grouping.get(field, (field,))
    }
    assert represented == set(sample.document)
    history = sample.document["history"]
    assert isinstance(history, dict)
    assert set(history) == _record_fields(root / "history.py", "InputHistory")
    inputs = history["inputs"]
    assert isinstance(inputs, list) and isinstance(inputs[0], dict)
    assert set(inputs[0]) == _record_fields(root / "history.py", "InputRecord")
    before, records = inputs[0]["before"], inputs[0]["records"]
    assert isinstance(before, dict)
    assert set(before) == _record_fields(root / "history.py", "UndoSnapshot")
    watcher = before["watcher"]
    assert isinstance(watcher, dict)
    assert set(watcher) == _record_fields(root / "history.py", "WatcherState")
    assert "plugins" not in before and "plugin_state" not in sample.document
    assert isinstance(records, list) and isinstance(records[0], dict)
    assert set(records[0]) == _record_fields(root / "history.py", "HistoryRecord")
