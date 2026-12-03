"""Manual compaction end to end (Source compact_session + _save/_complete/_publish, S19).

Real compositions: lock, load, request, preparation (Historian through the actual runtime
model service over a scripted transport), adoption, manual binding with checkpoint admission,
the shared FileStore frontier and completion. Only the unwritten codecs are replaced, by a
typed vault that round-trips whole states/checkpoints by token (the wire codec is another
phase); the history wire is the same stand-in used by the assembly tests, installed both as
the injected encoder and under checkpoint admission so the hashes agree.
"""

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Self

import httpx
import pytest
from session_state_fakes import case
from test_compaction_assemble import CREATED, PLUGINS, encode, wire
from test_historian_summary import caller, summary
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.application.contracts import RecentTurnCount
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.automatic.gate.contracts import PrepareRequest
from backend_logic.sessions.compaction.automatic.preparer.port import SessionPreparer
from backend_logic.sessions.compaction.checkpoint.contracts import Checkpoint
from backend_logic.sessions.compaction.checkpoint.encode import run as checkpoint_encoding
from backend_logic.sessions.compaction.checkpoint.encode.contracts import EncodedCheckpoint
from backend_logic.sessions.compaction.checkpoint.encode.pipeline import Pipe as CheckpointPipe
from backend_logic.sessions.compaction.complete import run as completing
from backend_logic.sessions.compaction.complete.contracts import AfterCommitContext, CompactRecord
from backend_logic.sessions.compaction.complete.contracts import Input as CompleteInput
from backend_logic.sessions.compaction.manual import run as compacting
from backend_logic.sessions.compaction.manual.contracts import Input
from backend_logic.sessions.compaction.manual.publish import run as manual_publishing
from backend_logic.sessions.compaction.manual.publish.contracts import (
    Input as ManualPublishInput,
)
from backend_logic.sessions.compaction.prepare.assemble.contracts import Draft
from backend_logic.sessions.compaction.prepare.contracts import Compacted, Report
from backend_logic.sessions.compaction.prepare.preparation.contracts import BeforeCommit, Prepared
from backend_logic.sessions.compaction.prepare.progress.contracts import Event
from backend_logic.sessions.compaction.prepare.progress.emitter import Emitter
from backend_logic.sessions.compaction.prepare.request.contracts import Settings
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.publish.contracts import (
    KnownWrite,
    NotAttempted,
    PublicationError,
    Write,
)
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.decode import run as decoding
from backend_logic.sessions.state.decode.pipeline import Pipe as DecodePipe
from backend_logic.sessions.state.encode import run as state_encoding
from backend_logic.sessions.state.encode.contracts import EncodedState
from backend_logic.sessions.state.encode.pipeline import Pipe as StatePipe
from backend_logic.sessions.state.extensions import PluginDocuments
from backend_logic.sessions.state.history import CompactionEntry, HistoryRecord, InputHistory
from backend_logic.sessions.state.history_encode.contracts import HistoryImage
from backend_logic.sessions.state.history_encode.pipeline import Pipe as HistoryPipe
from backend_logic.storage.files import FileStore, JsonValue, WriteReceipt
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId

ADA = ActorId("C1")
# The shared runtime fixture's evidence sink admits only this session identity.
SID = "binding-session"
SETTINGS = Settings(RecentTurnCount(5), TokenCount(8192), TokenCount(300))


class Vault:
    """Whole-object stand-in for the unwritten state/checkpoint codecs, keyed by token."""

    def __init__(self) -> None:
        self.states: dict[str, SessionState] = {}
        self.checkpoints: dict[str, Checkpoint] = {}

    def install(self, monkeypatch: pytest.MonkeyPatch, locks: LockRegistry) -> None:
        vault = self

        class VaultState(StatePipe):
            def validate_and_encode(self) -> Self:
                state = self.container.input
                assert state is not None and locks.session(state.session_id).locked()
                token = f"state-{len(vault.states)}"
                vault.states[token] = deepcopy(state)
                document = {"schema_version": 35, "token": token, "revision": state.revision}
                self.container.output = EncodedState(json.dumps(document).encode())
                return self

        class VaultCheckpoint(CheckpointPipe):
            def validate_and_encode(self) -> Self:
                checkpoint = self.container.input
                assert checkpoint is not None
                vault.checkpoints[checkpoint.checkpoint_id] = deepcopy(checkpoint)
                document = {"checkpoint_id": checkpoint.checkpoint_id, "token": "checkpoint"}
                self.container.output = EncodedCheckpoint(json.dumps(document).encode())
                return self

        class VaultDecoder(DecodePipe):
            def decode_current_record(self) -> Self:
                initial = self.container.input
                assert initial is not None and isinstance(initial.document, dict)
                assert locks.session(initial.expected_identity).locked()
                token = initial.document["token"]
                assert isinstance(token, str)
                self.container.state = deepcopy(vault.states[token])
                return self

        def history_wire(pipe: HistoryPipe) -> HistoryPipe:
            source = pipe.container.input
            assert source is not None
            pipe.container.output = HistoryImage(wire(source))
            return pipe

        monkeypatch.setattr(state_encoding, "Pipe", VaultState)
        monkeypatch.setattr(checkpoint_encoding, "Pipe", VaultCheckpoint)
        monkeypatch.setattr(decoding, "Pipe", VaultDecoder)
        monkeypatch.setattr(HistoryPipe, "encode_current_timeline", history_wire)


class RecordingStore(FileStore):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.writes: list[str] = []

    def write_bytes(self, relative: str, payload: bytes) -> WriteReceipt:
        self.writes.append(relative)
        return super().write_bytes(relative, payload)


class Collector:
    """Records every event; may refuse one stage, or run an effect on one stage."""

    def __init__(self) -> None:
        self.events: list[Event] = []
        self.raise_at: str | None = None
        self.effect_at: tuple[str, Callable[[], None]] | None = None

    def accept(self, event: Event) -> None:
        self.events.append(event)
        if self.effect_at is not None and event.stage == self.effect_at[0]:
            self.effect_at[1]()
        if event.stage == self.raise_at:
            raise RuntimeError(f"sink refuses {event.stage}")

    def trace(self) -> list[tuple[str, int, int]]:
        return [(item.stage, item.completed_units, item.total_units) for item in self.events]


class Log:
    def __init__(self) -> None:
        self.entries: list[CompactRecord] = []

    def record(self, entry: CompactRecord) -> None:
        self.entries.append(entry)


def session(identity: str, *, turns: int = 10, revision: int = 7) -> SessionState:
    state = case(identity, revision, "unspoken").state
    template = state.history.inputs[0]
    state.history = InputHistory(
        0,
        [
            replace(
                deepcopy(template),
                turn_number=turn,
                records=[
                    HistoryRecord(ADA, f"public line {turn}", "speech", False, None, "cluster")
                ],
            )
            for turn in range(1, turns + 1)
        ],
    )
    state.story_summary = "OLD"
    state.plugin_state = PluginDocuments(deepcopy(PLUGINS))
    return state


def persist(store: FileStore, vault: Vault, state: SessionState) -> None:
    token = f"seed-{state.session_id}"
    vault.states[token] = deepcopy(state)
    document: JsonValue = {"schema_version": 35, "token": token, "revision": state.revision}
    store.write_json(f"sessions/{state.session_id}/state.json", document)


def disk(store: FileStore, vault: Vault, identity: str) -> SessionState:
    document = store.read_json(f"sessions/{identity}/state.json")
    assert isinstance(document, dict) and isinstance(document["token"], str)
    return vault.states[document["token"]]


async def keep(draft: Draft) -> Draft:
    return draft


def refuse(write: Write) -> None:
    raise AssertionError(f"no {write} write may be announced")


def clock() -> str:
    return CREATED


@dataclass(frozen=True)
class HookView:
    """What the after-commit step could see (spec case 2)."""

    revision_on_disk: int
    logged: int
    completed_seen: bool
    locked: bool


class Harness:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp_path = tmp_path
        (tmp_path / "data").mkdir(mode=0o700)
        self.store = RecordingStore(tmp_path / "data")
        self.locks = LockRegistry()
        self.vault = Vault()
        self.vault.install(monkeypatch, self.locks)
        self.sink = Collector()
        self.log = Log()
        self.contexts: list[AfterCommitContext] = []
        self.views: list[HookView] = []
        self.hook_error: BaseException | None = None
        self.received: list[httpx.Request] = []

    async def after_commit(self, context: AfterCommitContext) -> None:
        identity = context.state.session_id
        self.contexts.append(context)
        self.views.append(
            HookView(
                disk(self.store, self.vault, identity).revision,
                len(self.log.entries),
                any(item.stage == "completed" for item in self.sink.events),
                self.locks.session(identity).locked(),
            )
        )
        context.state.story_summary = "MUTATED BY HOOK"
        if self.hook_error is not None:
            raise self.hook_error

    def seed(self, state: SessionState) -> None:
        persist(self.store, self.vault, state)
        self.store.writes.clear()

    async def compact(
        self,
        identity: str,
        *,
        reply: Callable[[httpx.Request], httpx.Response] | None = None,
        before_commit: BeforeCommit = keep,
    ) -> Report | Compacted:
        def handle(item: httpx.Request) -> httpx.Response:
            self.received.append(item)
            return summary("NEW SUMMARY") if reply is None else reply(item)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            call = caller(runtime_for(Store(self.tmp_path), client), [])
            return await compacting.run(
                Input(SessionId(identity), SETTINGS),
                store=self.store,
                locks=self.locks,
                call=call,
                before_commit=before_commit,
                after_commit=self.after_commit,
                log=self.log,
                encode=encode,
                clock=clock,
                sink=self.sink,
            )


def checkpoint_path(identity: str, checkpoint_id: str) -> str:
    return f"sessions/{identity}/backups/compaction.{checkpoint_id}.json"


async def test_manual_compaction_publishes_checkpoint_then_state_and_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    run.seed(session(SID))
    out = await run.compact(SID)
    assert isinstance(out, Compacted)
    assert (out.trigger, out.compaction_id, out.cutoff_turn_number) == ("manual", "c000001", 6)
    assert (out.evicted_records, out.kept_records, out.undo_depth) == (5, 5, 1)
    assert (out.estimated_context, out.threshold, out.context_max) == (None, None, 8192)
    # S19 case 1: seven numbered events, the last carrying the returned result itself.
    assert run.sink.trace() == [
        ("checking", 0, 0),
        ("summarizing", 0, 1),
        ("model_completed", 1, 1),
        ("before_commit", 1, 1),
        ("checkpointing", 1, 1),
        ("committing", 1, 1),
        ("completed", 1, 1),
    ]
    assert [item.sequence for item in run.sink.events] == list(range(1, 8))
    assert {item.operation_id for item in run.sink.events} == {"c000001"}
    assert run.sink.events[-1].result is out
    assert all(item.error_type is None for item in run.sink.events)
    assert run.store.writes == [checkpoint_path(SID, "c000001"), f"sessions/{SID}/state.json"]
    published = disk(run.store, run.vault, SID)
    assert published.revision == 8
    assert [item.turn_number for item in published.history.inputs] == [6, 7, 8, 9, 10]
    assert published.history.compacted_through == 5
    assert published.story_summary == "NEW SUMMARY"
    assert published.plugin_state.by_plugin == PLUGINS
    assert published.compaction_stack == [
        CompactionEntry("c000001", None, "manual", CREATED, 6, 10, 8)
    ]
    checkpoint = run.vault.checkpoints["c000001"]
    assert (checkpoint.base_revision, checkpoint.before_story_summary) == (7, "OLD")
    assert [item.turn_number for item in checkpoint.before_history.inputs] == list(range(1, 11))
    # The manual record is filed at the cutoff turn (runner.py 3595-3599).
    assert run.log.entries == [
        CompactRecord(SessionId(SID), 6, "manual", "c000001", 6, 5, 5, None, None)
    ]
    assert len(run.received) == 1


async def test_after_commit_sees_the_durable_state_under_the_lock_before_completed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    run.seed(session(SID))
    out = await run.compact(SID)
    assert isinstance(out, Compacted)
    (context,) = run.contexts
    # Source keys game, cutoff, evicted, result; `evicted` is a record count.
    assert (context.cutoff, context.evicted, context.result) == (6, 5, out)
    assert context.result is out and context.state.revision == 8
    assert run.views == [HookView(8, 1, False, True)]
    # The hook's mutation of its detached copy is never saved (Source: never re-saved).
    assert disk(run.store, run.vault, SID).story_summary == "NEW SUMMARY"


async def test_failure_after_commit_is_not_a_failed_compaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    run.seed(session(SID))
    run.hook_error = RuntimeError("plugin runtime gave up")
    with pytest.raises(RuntimeError, match="gave up") as caught:
        await run.compact(SID)
    assert "do not replay" in caught.value.__notes__[0]
    assert disk(run.store, run.vault, SID).revision == 8
    assert [item.stage for item in run.sink.events][-2:] == ["checkpointing", "committing"]
    assert len(run.log.entries) == 1
    assert not run.locks.session(SID).locked()


async def test_refusal_before_the_state_write_reports_failed_and_keeps_the_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    run.seed(session(SID))
    run.sink.raise_at = "committing"
    with pytest.raises(PublicationError) as caught:
        await run.compact(SID)
    report = caught.value.report
    assert report.phase == "state" and isinstance(report.state, NotAttempted)
    assert isinstance(report.checkpoint, KnownWrite)
    assert isinstance(caught.value.__cause__, RuntimeError)
    # Declared divergence: the Source unlinked the checkpoint here; D retains it.
    assert run.store.path(checkpoint_path(SID, "c000001")).exists()
    assert disk(run.store, run.vault, SID).revision == 7
    assert run.sink.trace()[-2:] == [("committing", 1, 1), ("failed", 1, 1)]
    assert run.sink.events[-1].error_type == "RuntimeError"
    assert run.sink.events[-1].sequence == 7
    assert run.log.entries == [] and run.contexts == []


async def test_refusal_before_the_checkpoint_write_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    run.seed(session(SID))
    run.sink.raise_at = "checkpointing"
    with pytest.raises(PublicationError) as caught:
        await run.compact(SID)
    assert caught.value.report.phase == "checkpoint"
    assert isinstance(caught.value.report.checkpoint, NotAttempted)
    assert run.store.writes == []
    assert run.sink.trace()[-1] == ("failed", 1, 1) and run.sink.events[-1].sequence == 6


async def test_an_existing_checkpoint_id_is_never_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    run.seed(session(SID))
    sentinel = run.store.path(checkpoint_path(SID, "c000001"))

    def collide() -> None:
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        sentinel.write_bytes(b"sentinel")

    run.sink.effect_at = ("before_commit", collide)
    with pytest.raises(PublicationError) as caught:
        await run.compact(SID)
    assert isinstance(caught.value.__cause__, FileExistsError)
    assert sentinel.read_bytes() == b"sentinel"
    assert run.store.writes == []
    # The event keeps the Source's exception type, not the receipt wrapper.
    assert run.sink.events[-1].error_type == "FileExistsError"
    assert [item.stage for item in run.sink.events][-2:] == ["checkpointing", "failed"]


async def test_small_history_is_skipped_without_request_or_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    run.seed(session(SID, turns=3))
    out = await run.compact(SID)
    assert out == Report(
        "not_needed",
        "manual",
        "History smaller than the retained window.",
        None,
        None,
        TokenCount(8192),
        0,
    )
    assert run.sink.trace() == [("checking", 0, 0), ("skipped", 0, 0)]
    assert run.sink.events[-1].result == out
    assert run.store.writes == [] and run.received == [] and run.log.entries == []


async def test_unknown_session_raises_before_any_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    with pytest.raises(SessionNotFoundError):
        await run.compact("ghost")
    assert run.sink.events == [] and run.store.writes == []


async def test_a_failed_model_call_reports_failed_once_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    run.seed(session(SID))
    with pytest.raises(Exception, match=".") as caught:
        await run.compact(SID, reply=lambda _: httpx.Response(400, json={"error": "bad"}))
    assert not isinstance(caught.value, PublicationError)
    assert run.sink.trace() == [("checking", 0, 0), ("summarizing", 0, 1), ("failed", 0, 1)]
    assert run.store.writes == [] and disk(run.store, run.vault, SID).revision == 7


async def test_second_compaction_chains_to_the_previous_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    # Coherent with an earlier compaction that evicted turn 1 when the history ended at 3,
    # committed at revision 7; ten inputs (2..11) have been played since.
    first = session(SID, turns=11)
    first.history = InputHistory(1, first.history.inputs[1:])
    first.compaction_stack = [CompactionEntry("c000001", None, "manual", CREATED, 2, 3, 7)]
    run.seed(first)
    placeholder = run.store.path(checkpoint_path(SID, "c000001"))
    placeholder.parent.mkdir(parents=True)
    placeholder.write_bytes(b"older checkpoint")
    out = await run.compact(SID)
    assert isinstance(out, Compacted)
    assert (out.compaction_id, out.undo_depth, out.cutoff_turn_number) == ("c000002", 2, 7)
    assert run.vault.checkpoints["c000002"].parent_id == "c000001"
    stack = disk(run.store, run.vault, SID).compaction_stack
    assert [(item.checkpoint_id, item.parent_id) for item in stack] == [
        ("c000001", None),
        ("c000002", "c000001"),
    ]
    assert placeholder.read_bytes() == b"older checkpoint"


async def test_automatic_preparer_returns_the_whole_prepared_compaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    state = session(SID)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: summary("AUTO"))
    ) as client:
        preparer = SessionPreparer(
            state,
            Settings(RecentTurnCount(200), TokenCount(8192), TokenCount(300)),
            store=run.store,
            call=caller(runtime_for(Store(tmp_path), client), []),
            before_commit=keep,
            encode=encode,
            clock=clock,
        )
        out = await preparer.prepare(PrepareRequest(11, EstimatedTokens(120), TokenCount(100)))
    assert isinstance(out, Prepared)
    # Adaptive window (S16): automatic, over threshold, 8 < 10 <= 200 keeps the newest half.
    assert out.assembled.result.cutoff_turn_number == 6
    assert out.assembled.state.entry.trigger == "automatic"
    assert (out.assembled.result.estimated_context, out.assembled.result.threshold) == (120, 100)
    assert (out.completed_units, out.total_units) == (1, 1)
    assert state.story_summary == "OLD" and len(state.history.inputs) == 10
    assert run.store.writes == []
    # Completion of an automatic compaction files its record at the owning turn (max + 1).
    published = deepcopy(state)
    published.compaction_stack = [out.assembled.state.entry]
    emitted = Collector()
    seen: list[AfterCommitContext] = []

    async def observe(context: AfterCommitContext) -> None:
        seen.append(context)

    done = await completing.run(
        CompleteInput(
            published,
            out.assembled.result,
            out.assembled.state.checkpoint.max_turn_number,
            out.completed_units,
            out.total_units,
        ),
        log=run.log,
        after_commit=observe,
        emitter=Emitter("c000001", emitted),
    )
    assert done is out.assembled.result
    assert [(item.cutoff, item.evicted) for item in seen] == [(6, 5)]
    assert run.log.entries == [
        CompactRecord(
            SessionId(SID),
            11,
            "automatic",
            "c000001",
            6,
            5,
            5,
            EstimatedTokens(120),
            TokenCount(100),
        )
    ]
    assert emitted.trace() == [("completed", 1, 1)]


async def test_manual_binding_refuses_a_candidate_without_one_revision_advance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path, monkeypatch)
    state = session(SID)
    entry = CompactionEntry("c000001", None, "manual", CREATED, 6, 10, 8)
    state.compaction_stack = [entry]
    checkpoint = Checkpoint(
        5,
        "c000001",
        None,
        "manual",
        CREATED,
        7,
        6,
        10,
        deepcopy(state.history),
        "",
        "",
        "",
        "",
        "",
        [],
    )
    async with run.locks.session(SID):
        with pytest.raises(PublicationError) as caught:
            manual_publishing.run(
                ManualPublishInput(state, 7, checkpoint), store=run.store, announce=refuse
            )
    assert caught.value.report.phase == "binding"
    assert isinstance(caught.value.__cause__, ValueError)
    assert "one revision advance" in str(caught.value.__cause__)
    assert run.store.writes == []
