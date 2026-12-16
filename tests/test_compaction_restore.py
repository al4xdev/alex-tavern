"""Undo of the newest compaction end to end, real codecs on disk (Source runner 3631-3745).

Each test seeds a schema36 session with the real encoder, compacts it with the real manual
run (Historian over a scripted transport), then restores. The S22 spec numbers the cases.
"""

from copy import deepcopy
from pathlib import Path

import httpx
import pytest
from test_compaction_manual import SETTINGS, SID, Collector, Log, clock, session
from test_historian_summary import caller, summary
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.sessions.compaction.manual import run as compacting
from backend_logic.sessions.compaction.manual.contracts import Input as CompactInput
from backend_logic.sessions.compaction.restore import run as restoring
from backend_logic.sessions.compaction.restore.committed import run as restore_committed
from backend_logic.sessions.compaction.restore.contracts import (
    Input,
    NotRestored,
    Restored,
    RestoreRecord,
)
from backend_logic.sessions.compaction.restore.pipeline import NO_CHECKPOINT
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.publish import run as publishing
from backend_logic.sessions.publish.contracts import Announce
from backend_logic.sessions.publish.contracts import Input as PublishInput
from backend_logic.sessions.publish.contracts import Output as PublishOutput
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.encode import run as state_encoding
from backend_logic.sessions.state.history_encode import run as history_encoding
from backend_logic.sessions.state.load import run as loading
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class RestoreLog:
    def __init__(self) -> None:
        self.entries: list[RestoreRecord] = []

    def record(self, entry: RestoreRecord) -> None:
        self.entries.append(entry)


class Harness:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        (tmp_path / "data").mkdir(mode=0o700)
        self.store = FileStore(tmp_path / "data")
        self.locks = LockRegistry()
        self.log = RestoreLog()

    def write(self, state: SessionState) -> None:
        self.store.write_bytes(
            f"sessions/{state.session_id}/state.json", state_encoding.run(state).data
        )

    def read(self) -> SessionState:
        state = loading.run(SessionId(SID), store=self.store).state
        assert state is not None
        return state

    def seed(self) -> SessionState:
        state = session(SID)
        self.write(state)
        return state

    async def compact(self) -> None:
        transport = httpx.MockTransport(lambda _: summary("NEW SUMMARY"))
        async with httpx.AsyncClient(transport=transport) as client:
            await compacting.run(
                CompactInput(SessionId(SID), SETTINGS),
                store=self.store,
                locks=self.locks,
                call=caller(runtime_for(Store(self.tmp_path), client), []),
                log=Log(),
                encode=history_encoding.run,
                clock=clock,
                sink=Collector(),
            )

    def append_turn(self) -> None:
        state = self.read()
        later = deepcopy(state.history.inputs[-1])
        later.turn_number += 1
        state.history.inputs.append(later)
        state.revision += 1
        self.write(state)

    async def restore(self, identity: str = SID) -> Restored | NotRestored:
        return await restoring.run(
            Input(SessionId(identity)),
            store=self.store,
            locks=self.locks,
            log=self.log,
        )


async def test_restore_brings_back_the_prefix_and_keeps_later_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path)
    seeded = run.seed()
    await run.compact()
    run.append_turn()
    # The shared publication frontier is the restore's commit seam (plugin-seams.md).
    published: list[tuple[int, bool, int]] = []
    core = publishing.run

    def wrapped(
        initial: PublishInput, *, store: FileStore, announce: Announce | None = None
    ) -> PublishOutput:
        assert announce is None  # Restore announces nothing; it has no progress events.
        result = core(initial, store=store)
        published.append(
            (initial.candidate.revision, run.locks.session(SID).locked(), len(run.log.entries))
        )
        return result

    monkeypatch.setattr(publishing, "run", wrapped)
    out = await run.restore()
    # S22 case 1.
    assert out == Restored("c000001", 5, 11, 11, 0)
    state = run.read()
    assert state.revision == 10 and state.compaction_stack == []
    assert state.story_summary == "OLD" and state.history.compacted_through == 0
    assert [item.turn_number for item in state.history.inputs] == list(range(1, 12))
    assert state.history.inputs[:10] == seeded.history.inputs
    # The checkpoint is immutable evidence: never removed by a restore.
    assert run.store.path(f"sessions/{SID}/backups/compaction.c000001.json").exists()
    assert run.log.entries == [RestoreRecord(SessionId(SID), True, "", 11)]
    # One durable write of the restored state, under the lock, before the log entry.
    assert published == [(10, True, 0)]
    assert not run.locks.session(SID).locked()


async def test_committed_seam_sees_a_logged_restore_once_and_never_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`compaction.restore.committed` is the former restore after-commit seam."""
    run = Harness(tmp_path)
    run.seed()
    seen: list[tuple[int, Restored, bool, int]] = []
    failing = False

    async def observe(initial: SessionState, *, result: Restored) -> None:
        seen.append(
            (initial.revision, result, run.locks.session(SID).locked(), len(run.log.entries))
        )
        if failing:
            raise RuntimeError("observer boom")

    monkeypatch.setattr(restore_committed, "run", observe)
    # A refusal is not a commit: the seam does not run.
    assert await run.restore() == NotRestored(NO_CHECKPOINT, 0)
    assert seen == []
    await run.compact()
    out = await run.restore()
    assert seen == [(9, out, True, 2)]
    # A failing observer propagates as post-commit: the restore is durable already.
    await run.compact()
    failing = True
    with pytest.raises(RuntimeError, match="observer boom") as caught:
        await run.restore()
    assert "Compaction restore already committed; do not repeat it" in caught.value.__notes__
    assert run.read().compaction_stack == [] and len(run.log.entries) == 3


async def test_restore_without_later_turns(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()
    await run.compact()
    assert await run.restore() == Restored("c000001", 5, 10, 10, 0)
    assert run.read().revision == 9
    assert run.log.entries[0].turn_number == 10


async def test_empty_stack_and_unknown_session(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()
    before = run.store.path(f"sessions/{SID}/state.json").read_bytes()
    assert await run.restore() == NotRestored(NO_CHECKPOINT, 0)
    assert run.store.path(f"sessions/{SID}/state.json").read_bytes() == before
    assert run.log.entries == [RestoreRecord(SessionId(SID), False, NO_CHECKPOINT, 10)]
    with pytest.raises(SessionNotFoundError):
        await run.restore("ghost")
    assert len(run.log.entries) == 1


async def test_refusals_leave_the_state_untouched(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()
    await run.compact()
    path = run.store.path(f"sessions/{SID}/backups/compaction.c000001.json")
    checkpoint = path.read_bytes()
    path.unlink()
    # S22 case 5: only the exception type, never the path-bearing message.
    assert await run.restore() == NotRestored("FileNotFoundError", 1)
    path.write_bytes(checkpoint)
    state = run.read()
    state.story_summary = "EDITED"
    run.write(state)
    # S22 case 7.
    assert await run.restore() == NotRestored("Story summary diverged after compaction", 1)
    assert run.read().compaction_stack[-1].checkpoint_id == "c000001"
    assert [entry.restored for entry in run.log.entries] == [False, False]


async def test_failed_state_write_is_a_refusal_named_by_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Sealed S22 case 18: save_game hit IsADirectoryError, caught as a refusal.
    run = Harness(tmp_path)
    run.seed()
    await run.compact()
    path = run.store.path(f"sessions/{SID}/state.json")
    core = publishing.run

    def occupying(
        initial: PublishInput, *, store: FileStore, announce: Announce | None = None
    ) -> PublishOutput:
        assert announce is None
        path.unlink()
        path.mkdir()
        (path / "occupant").write_bytes(b"x")
        return core(initial, store=store)

    monkeypatch.setattr(publishing, "run", occupying)
    out = await run.restore()
    assert out == NotRestored("IsADirectoryError", 1)
    assert [entry.restored for entry in run.log.entries] == [False]
    assert (path / "occupant").read_bytes() == b"x"
    assert not run.locks.session(SID).locked()


async def test_two_level_chain_restores_newest_first(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()
    await run.compact()
    for _ in range(5):
        run.append_turn()
    await run.compact()
    assert [item.checkpoint_id for item in run.read().compaction_stack] == ["c000001", "c000002"]
    first = await run.restore()
    assert isinstance(first, Restored)
    assert (first.compaction_id, first.remaining_undo_depth) == ("c000002", 1)
    second = await run.restore()
    assert isinstance(second, Restored)
    assert (second.compaction_id, second.remaining_undo_depth) == ("c000001", 0)
    state = run.read()
    assert [item.turn_number for item in state.history.inputs] == list(range(1, 16))
    assert state.story_summary == "OLD"
