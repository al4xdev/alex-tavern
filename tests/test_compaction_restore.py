"""Undo of the newest compaction end to end, real codecs on disk (Source runner 3631-3745).

Each test seeds a schema35 session with the real encoder, compacts it with the real manual
run (Historian over a scripted transport), then restores. The S22 spec numbers the cases.
"""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from test_compaction_manual import SETTINGS, SID, Collector, Log, clock, keep, session
from test_historian_summary import caller, summary
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.sessions.compaction.complete.contracts import AfterCommitContext as Compacted
from backend_logic.sessions.compaction.manual import run as compacting
from backend_logic.sessions.compaction.manual.contracts import Input as CompactInput
from backend_logic.sessions.compaction.prepare.assemble.contracts import Draft
from backend_logic.sessions.compaction.prepare.preparation.contracts import BeforeCommit
from backend_logic.sessions.compaction.restore import run as restoring
from backend_logic.sessions.compaction.restore.contracts import (
    AfterCommitContext,
    ConflictContext,
    Input,
    NotRestored,
    Restored,
    RestoreRecord,
)
from backend_logic.sessions.compaction.restore.pipeline import NO_CHECKPOINT, UNRESOLVED
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.encode import run as state_encoding
from backend_logic.sessions.state.extensions import PluginDocuments
from backend_logic.sessions.state.history_encode import run as history_encoding
from backend_logic.sessions.state.load import run as loading
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry

PLUGINS: dict[str, JsonValue] = {"alpha": {"k": 1, "nested": {"a": "x"}}, "beta": [1, 2]}


class Resolvers:
    def __init__(self, owners: frozenset[str] = frozenset()) -> None:
        self.owners = owners
        self.answer: JsonValue = None
        self.error: Exception | None = None
        self.calls: list[tuple[str, JsonValue, ConflictContext]] = []

    def owns(self, plugin_id: str) -> bool:
        return plugin_id in self.owners

    async def resolve(
        self, plugin_id: str, namespace: JsonValue, context: ConflictContext
    ) -> JsonValue:
        self.calls.append((plugin_id, deepcopy(namespace), context))
        if self.error is not None:
            raise self.error
        return self.answer


class RestoreLog:
    def __init__(self) -> None:
        self.entries: list[RestoreRecord] = []

    def record(self, entry: RestoreRecord) -> None:
        self.entries.append(entry)


async def ignore(context: Compacted) -> None:
    return None


async def set_alpha_k(draft: Draft) -> Draft:
    plugins = deepcopy(draft.plugins.by_plugin)
    alpha = plugins["alpha"]
    assert isinstance(alpha, dict)
    alpha["k"] = 2
    return replace(draft, plugins=PluginDocuments(plugins))


class Harness:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        (tmp_path / "data").mkdir(mode=0o700)
        self.store = FileStore(tmp_path / "data")
        self.locks = LockRegistry()
        self.resolvers = Resolvers()
        self.log = RestoreLog()
        self.contexts: list[AfterCommitContext] = []
        self.locked_in_hook: list[bool] = []
        self.hook_error: Exception | None = None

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
        state.plugin_state = PluginDocuments(deepcopy(PLUGINS))
        self.write(state)
        return state

    async def compact(self, before_commit: BeforeCommit = keep) -> None:
        transport = httpx.MockTransport(lambda _: summary("NEW SUMMARY"))
        async with httpx.AsyncClient(transport=transport) as client:
            await compacting.run(
                CompactInput(SessionId(SID), SETTINGS),
                store=self.store,
                locks=self.locks,
                call=caller(runtime_for(Store(self.tmp_path), client), []),
                before_commit=before_commit,
                after_commit=ignore,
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

    async def after_commit(self, context: AfterCommitContext) -> None:
        self.contexts.append(context)
        self.locked_in_hook.append(self.locks.session(SID).locked())
        if self.hook_error is not None:
            raise self.hook_error

    async def restore(self, identity: str = SID) -> Restored | NotRestored:
        return await restoring.run(
            Input(SessionId(identity)),
            store=self.store,
            locks=self.locks,
            resolvers=self.resolvers,
            after_commit=self.after_commit,
            log=self.log,
        )


async def test_restore_brings_back_the_prefix_and_keeps_later_turns(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    seeded = run.seed()
    await run.compact()
    run.append_turn()
    out = await run.restore()
    # S22 case 1.
    assert out == Restored("c000001", 5, 11, 11, 0)
    state = run.read()
    assert state.revision == 10 and state.compaction_stack == []
    assert state.story_summary == "OLD" and state.history.compacted_through == 0
    assert [item.turn_number for item in state.history.inputs] == list(range(1, 12))
    assert state.history.inputs[:10] == seeded.history.inputs
    assert state.plugin_state.by_plugin == PLUGINS
    # The checkpoint is immutable evidence: never removed by a restore.
    assert run.store.path(f"sessions/{SID}/backups/compaction.c000001.json").exists()
    assert run.log.entries == [RestoreRecord(SessionId(SID), True, "", 11)]
    # S22 case 16: a fresh reload, under the lock, after the log.
    (context,) = run.contexts
    assert context.result is out and context.state.revision == 10
    assert run.locked_in_hook == [True]
    assert not run.locks.session(SID).locked()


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
    assert len(run.log.entries) == 1 and run.contexts == []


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
    assert run.contexts == []


async def test_plugin_delta_is_inverted_and_conflicts_need_a_resolver(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()
    await run.compact(set_alpha_k)
    state = run.read()
    alpha = state.plugin_state.by_plugin["alpha"]
    assert isinstance(alpha, dict) and alpha["k"] == 2
    alpha["k"] = 3
    run.write(state)
    # S22 case 9: no resolver for alpha.
    assert await run.restore() == NotRestored(UNRESOLVED, 1, ("alpha",))
    # S22 case 11: the owner settles its whole namespace.
    run.resolvers = Resolvers(frozenset({"alpha"}))
    run.resolvers.answer = {"k": 99}
    out = await run.restore()
    assert isinstance(out, Restored)
    ((owner, namespace, context),) = run.resolvers.calls
    assert owner == "alpha" and namespace == {"k": 3, "nested": {"a": "x"}}
    assert context == ConflictContext(["/alpha/k"], "c000001")
    assert run.read().plugin_state.by_plugin == {"alpha": {"k": 99}, "beta": [1, 2]}


async def test_plugin_delta_without_a_later_change_is_simply_inverted(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()
    await run.compact(set_alpha_k)
    assert isinstance(await run.restore(), Restored)
    assert run.read().plugin_state.by_plugin == PLUGINS
    assert run.resolvers.calls == []


async def test_resolver_removal_and_resolver_errors(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()
    await run.compact(set_alpha_k)
    state = run.read()
    del state.plugin_state.by_plugin["alpha"]
    run.write(state)
    run.resolvers = Resolvers(frozenset({"alpha"}))
    # S22 case 15: a ValueError is a refusal, logged with its message.
    run.resolvers.error = ValueError("alpha cannot merge")
    assert await run.restore() == NotRestored("alpha cannot merge", 1)
    # S22 case 14: anything else propagates unlogged and releases the lock.
    run.resolvers.error = RuntimeError("alpha crashed")
    with pytest.raises(RuntimeError, match="crashed"):
        await run.restore()
    assert len(run.log.entries) == 1 and not run.locks.session(SID).locked()
    # S22 case 13: a namespace that is absent and resolved to None stays absent.
    run.resolvers.error = None
    assert isinstance(await run.restore(), Restored)
    assert run.resolvers.calls[-1][1] is None
    assert run.read().plugin_state.by_plugin == {"beta": [1, 2]}


async def test_failed_state_write_is_a_refusal_named_by_type(tmp_path: Path) -> None:
    # Sealed S22 case 18: save_game hit IsADirectoryError, caught; after-commit not called.
    run = Harness(tmp_path)
    run.seed()
    await run.compact(set_alpha_k)
    state = run.read()
    alpha = state.plugin_state.by_plugin["alpha"]
    assert isinstance(alpha, dict)
    alpha["k"] = 3
    run.write(state)
    path = run.store.path(f"sessions/{SID}/state.json")

    class Occupying(Resolvers):
        async def resolve(
            self, plugin_id: str, namespace: JsonValue, context: ConflictContext
        ) -> JsonValue:
            path.unlink()
            path.mkdir()
            (path / "occupant").write_bytes(b"x")
            return {"k": 99}

    run.resolvers = Occupying(frozenset({"alpha"}))
    out = await run.restore()
    assert out == NotRestored("IsADirectoryError", 1)
    assert run.contexts == [] and [entry.restored for entry in run.log.entries] == [False]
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
