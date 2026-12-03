"""Public undo end to end on disk, real codecs (Source runner 3161-3264; S23 spec cases)."""

from copy import deepcopy
from pathlib import Path

import httpx
import pytest
from test_compaction_manual import SETTINGS, SID, clock, keep
from test_compaction_restore import Harness
from test_historian_summary import caller, summary
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.presentation.contracts import OutputContext, OutputTexts
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.automatic.gate.contracts import PrepareRequest
from backend_logic.sessions.compaction.automatic.preparer.port import SessionPreparer
from backend_logic.sessions.compaction.prepare.contracts import Compacted
from backend_logic.sessions.compaction.prepare.preparation.contracts import Prepared
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.publish import run as publishing
from backend_logic.sessions.publish.contracts import Input as PublishInput
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.history import CompactionEntry, HistoryRecord
from backend_logic.sessions.state.history_encode import run as history_encoding
from backend_logic.sessions.undo import run as undoing
from backend_logic.sessions.undo.contracts import (
    AfterCommitContext,
    Input,
    NothingToUndo,
    Output,
    UndoContext,
    Undone,
    UndoRecord,
)
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.physical.contracts import ActorEntity, DurableState, PhysicalValue


class Passthrough:
    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        return initial


class Undo:
    def __init__(self, run: Harness) -> None:
        self.run = run
        self.order: list[str] = []
        self.before: list[tuple[SessionState, UndoContext]] = []
        self.after: list[AfterCommitContext] = []
        self.entries: list[UndoRecord] = []
        self.hook_error: Exception | None = None
        self.summary: str | None = None

    async def before_commit(self, state: SessionState, context: UndoContext) -> SessionState:
        self.before.append((deepcopy(state), context))
        if self.hook_error is not None:
            raise self.hook_error
        if self.summary is not None:
            state.story_summary = self.summary
        return state

    async def after_commit(self, context: AfterCommitContext) -> None:
        # The state is durable and the log is NOT yet written (Source order).
        assert self.run.read().revision == context.state.revision
        assert self.entries == [] or self.entries[-1].turn_number != context.turn_number
        self.order.append("after_commit")
        self.after.append(context)

    def record(self, entry: UndoRecord) -> None:
        self.order.append("log")
        self.entries.append(entry)

    async def __call__(self, identity: str = SID) -> Output:
        return await undoing.run(
            Input(SessionId(identity)),
            store=self.run.store,
            locks=self.run.locks,
            before_commit=self.before_commit,
            after_commit=self.after_commit,
            log=self,
            output_filter=Passthrough(),
            new_operation_id=lambda: "op",
        )


def seeded(tmp_path: Path) -> tuple[Harness, Undo]:
    run = Harness(tmp_path)
    state = run.seed()
    state.history.inputs[-1].before.scene.location = "before ten"
    run.write(state)
    return run, Undo(run)


async def test_undo_restores_the_last_input_snapshot(tmp_path: Path) -> None:
    run, undo = seeded(tmp_path)
    out = await undo()
    assert isinstance(out, Undone) and out.revision == 8
    state = run.read()
    assert state.revision == 8 and state.scene.location == "before ten"
    assert [item.turn_number for item in state.history.inputs] == list(range(1, 10))
    ((hooked, context),) = undo.before
    # The hook sees the restored candidate at the BASE revision.
    assert hooked.revision == 7 and hooked.scene.location == "before ten"
    assert context == UndoContext(10, 1)
    assert undo.order == ["after_commit", "log"]
    assert undo.entries == [UndoRecord(SessionId(SID), 10, 1)]
    assert not run.locks.session(SID).locked()


async def test_hook_mutation_is_published_and_hook_error_writes_nothing(tmp_path: Path) -> None:
    run, undo = seeded(tmp_path)
    before = run.store.path(f"sessions/{SID}/state.json").read_bytes()
    undo.hook_error = RuntimeError("hook failed")
    with pytest.raises(RuntimeError, match="hook failed"):
        await undo()
    assert run.store.path(f"sessions/{SID}/state.json").read_bytes() == before
    assert undo.entries == [] and undo.after == []
    undo.hook_error, undo.summary = None, "FROM HOOK"
    assert isinstance(await undo(), Undone)
    assert run.read().story_summary == "FROM HOOK"


async def test_nothing_to_undo_and_unknown_session(tmp_path: Path) -> None:
    run, undo = seeded(tmp_path)
    with pytest.raises(SessionNotFoundError):
        await undo("ghost")
    state = run.read()
    state.history.inputs.clear()
    run.write(state)
    assert await undo() == NothingToUndo()
    assert undo.entries == [] and undo.before == []


async def test_manual_compaction_floor_stops_undo(tmp_path: Path) -> None:
    run, undo = seeded(tmp_path)
    await run.compact()
    for expected in range(10, 5, -1):
        out = await undo()
        assert isinstance(out, Undone)
        assert undo.entries[-1].turn_number == expected
    # S23 case 14: the compacted prefix is not reachable by undo.
    assert await undo() == NothingToUndo()
    state = run.read()
    assert state.history.inputs == [] and state.history.compacted_through == 5
    assert [entry.checkpoint_id for entry in state.compaction_stack] == ["c000001"]


async def test_multi_record_input_and_controlled_actor_absent_rejection(tmp_path: Path) -> None:
    run, undo = seeded(tmp_path)
    state = run.read()
    c1, c2 = ActorId("C1"), ActorId("C2")
    state.history.inputs[-1].records.extend(
        [
            HistoryRecord(c1, "narration line", "narration", False, None, "cluster"),
            HistoryRecord(c2, "reply line", "speech", False, None, "cluster"),
        ]
    )
    run.write(state)
    out = await undo()
    assert isinstance(out, Undone)
    assert undo.entries == [UndoRecord(SessionId(SID), 10, 3)]

    # S23 case 15 declared divergence: Source committed when the snapshot lacked the
    # controlled actor; D's admission rejects before publish so state stays valid.
    state = run.read()
    state.history.inputs[-1].before.scene.present_characters = ["Player"]
    run.write(state)
    before = run.store.path(f"sessions/{SID}/state.json").read_bytes()
    with pytest.raises(ValueError, match="controlled character must always be present"):
        await undo()
    assert run.store.path(f"sessions/{SID}/state.json").read_bytes() == before
    assert len(undo.after) == 1 and len(undo.entries) == 1


async def test_invalid_durable_after_before_commit_writes_nothing(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()
    undo = Undo(run)
    before = run.store.path(f"sessions/{SID}/state.json").read_bytes()

    async def inject_unknown_actor(state: SessionState, context: UndoContext) -> SessionState:
        undo.before.append((deepcopy(state), context))
        state.durable_state = DurableState(
            {
                "C9": ActorEntity(
                    "C9",
                    "ghost",
                    "Harbor",
                    0,
                    "boot",
                    {"vitality": PhysicalValue("active", 0, "boot", None)},
                )
            }
        )
        return state

    with pytest.raises(ValueError):
        await undoing.run(
            Input(SessionId(SID)),
            store=run.store,
            locks=run.locks,
            before_commit=inject_unknown_actor,
            after_commit=undo.after_commit,
            log=undo,
            output_filter=Passthrough(),
            new_operation_id=lambda: "op",
        )
    assert run.store.path(f"sessions/{SID}/state.json").read_bytes() == before
    assert undo.after == [] and undo.entries == []


async def test_automatic_owned_input_and_non_top_binding_rejection(tmp_path: Path) -> None:
    run, undo = seeded(tmp_path)
    state = run.read()
    transport = httpx.MockTransport(lambda _: summary("AUTO SUMMARY"))
    async with httpx.AsyncClient(transport=transport) as client:
        preparer = SessionPreparer(
            state,
            SETTINGS,
            store=run.store,
            call=caller(runtime_for(Store(tmp_path), client), []),
            before_commit=keep,
            encode=history_encoding.run,
            clock=clock,
        )
        prepared = await preparer.prepare(
            PrepareRequest(11, EstimatedTokens(5000), TokenCount(4000))
        )
    assert isinstance(prepared, Prepared)
    assert isinstance(prepared.assembled.result, Compacted)
    compacted = prepared.assembled.state
    adopted = deepcopy(state)
    adopted.history = deepcopy(compacted.history)
    adopted.story_summary = compacted.story_summary
    adopted.plugin_state = deepcopy(compacted.plugin_state)
    adopted.compaction_stack.append(compacted.entry)
    turn11 = deepcopy(state.history.inputs[-1])
    turn11.turn_number = 11
    turn11.before.scene.location = "before eleven"
    turn11.automatic_compaction_checkpoint_id = prepared.assembled.result.compaction_id
    adopted.history.inputs.append(turn11)
    adopted.revision += 1
    publishing.run(PublishInput(adopted, compacted.checkpoint), store=run.store)

    # S23 case 11: binding to a non-top automatic checkpoint fails before reading checkpoint.
    non_top = deepcopy(adopted)
    non_top.compaction_stack.append(
        CompactionEntry("c000002", "c000001", "manual", "later", 6, 10, non_top.revision)
    )
    run.write(non_top)
    with pytest.raises(
        ValueError, match="Restore newer compaction before undoing its parent input"
    ):
        await undo()
    assert undo.entries == []

    # S23 case 10: owning turn-11 undo restores the checkpoint's before_history and keeps file.
    run.write(adopted)
    out = await undo()
    assert isinstance(out, Undone) and out.revision == adopted.revision + 1
    restored = run.read()
    assert [item.turn_number for item in restored.history.inputs] == list(range(1, 11))
    assert restored.story_summary == "OLD"
    assert restored.compaction_stack == []
    assert restored.scene.location == "before eleven"
    assert run.store.path(f"sessions/{SID}/backups/compaction.c000001.json").is_file()
