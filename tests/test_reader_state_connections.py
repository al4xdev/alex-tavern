"""Real load/projection/presentation runs; finite admission/projection, no runtime claim.

The presentation stage is the `sessions.reader.present` seam; tests install a stand-in
wrapper there the way a Plugins 2 wrap would replace its `run`.
"""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, Self

import pytest
from reader_projection_fakes import (
    install_projection,
    projection_case,
    textless_projection_case,
)
from session_state_fakes import install_decoder

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.reader.contracts import ReaderState
from backend_logic.sessions.reader.present import run as presenting
from backend_logic.sessions.reader.project import run as projecting
from backend_logic.sessions.reader.project.contracts import Input as ProjectionInput
from backend_logic.sessions.reader.read import run as reading
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.read import run as canonical_read
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.events.validate.pipeline import Pipe as EventValidationPipe

type Mode = Literal["normal", "fail"]


@dataclass
class Present:
    locks: LockRegistry
    mode: Mode = "normal"
    entered: asyncio.Event | None = None
    release: asyncio.Event | None = None
    calls: list[ReaderState] = field(default_factory=list)

    async def run(self, initial: ReaderState) -> ReaderState:
        assert any(self.locks.session(sid).locked() for sid in ("alpha", "beta"))
        self.calls.append(deepcopy(initial))
        if self.entered is not None:
            self.entered.set()
        if self.release is not None:
            await self.release.wait()
        if self.mode == "fail":
            raise RuntimeError("private-provider-error")
        return replace(
            initial,
            history=[
                replace(row, content=f"shown:{row.content}" if row.content.strip() else row.content)
                for row in initial.history
            ],
        )

    def install(self, monkeypatch: pytest.MonkeyPatch) -> Self:
        monkeypatch.setattr(presenting, "run", self.run)
        return self


@pytest.mark.parametrize("finite", [True, False])
async def test_source_shaped_states_cross_real_runs_and_viewer_projected_presentation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, finite: bool
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    alpha, beta = projection_case("alpha", 3, "own-a"), projection_case("beta", 8, "own-b")
    for sample in (alpha, beta):
        store.write_json(
            f"sessions/{sample.canonical.state.session_id}/state.json", sample.canonical.document
        )
    install_decoder(monkeypatch, (alpha.canonical, beta.canonical), locks, asyncio.Event())
    if finite:
        install_projection(monkeypatch, (alpha, beta))
    transform = Present(locks).install(monkeypatch)
    result = await reading.run(
        SessionId("alpha"),
        store=store,
        locks=locks,
    )
    other = await reading.run(
        SessionId("beta"),
        store=store,
        locks=locks,
    )
    assert result.history[0].content == "shown:own-a"
    assert other.history[0].content == "shown:own-b"
    assert (result.revision, other.revision) == (3, 8)
    assert result.events == alpha.occurrences.events
    assert result.pending_decisions == alpha.decisions
    assert result.actors[1].label == "an unfamiliar person"
    assert result.can_undo and result.compaction_depth == 0
    assert "other-private" not in repr(result) and "Bea" not in repr(result)
    # The seam receives exactly the viewer projection, never canonical private rows.
    assert [call.history[0].content for call in transform.calls] == ["own-a", "own-b"]
    assert transform.calls[0] == replace(result, history=transform.calls[0].history)
    assert "other-private" not in repr(transform.calls)
    result.scene.present_characters.clear()
    result.history[0].content = "client edit"
    assert store.read_json("sessions/alpha/state.json") == alpha.canonical.document
    assert alpha.scene.present_characters == ["Ada", "an unfamiliar person"]
    assert alpha.history[0].content == "own-a"
    assert not locks.session("alpha").locked()


async def test_presentation_failure_does_not_replay_or_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    sample = projection_case("alpha", 3, "own")
    store.write_json("sessions/alpha/state.json", sample.canonical.document)
    install_decoder(monkeypatch, (sample.canonical,), locks, asyncio.Event())
    install_projection(monkeypatch, (sample,))
    transform = Present(locks, "fail").install(monkeypatch)
    with pytest.raises(BoundaryError) as captured:
        await reading.run(
            SessionId("alpha"),
            store=store,
            locks=locks,
        )
    error = captured.value
    assert (error.phase, error.operation, error.operation_id, error.committed) == (
        "output",
        "state",
        None,
        False,
    )
    assert "private-provider-error" not in str(error)
    assert error.__cause__ is not None
    assert len(transform.calls) == 1
    assert not locks.session("alpha").locked()
    assert store.read_json("sessions/alpha/state.json") == sample.canonical.document
    assert not (tmp_path / "sessions/alpha/presentation.json").exists()


async def test_one_lock_spans_projection_and_async_output_without_nested_acquire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    alpha, beta = projection_case("alpha", 3, "own-a"), projection_case("beta", 8, "own-b")
    for sample in (alpha, beta):
        store.write_json(
            f"sessions/{sample.canonical.state.session_id}/state.json", sample.canonical.document
        )
    install_decoder(monkeypatch, (alpha.canonical, beta.canonical), locks, asyncio.Event())
    install_projection(monkeypatch, (alpha, beta))
    entered, release = asyncio.Event(), asyncio.Event()
    Present(locks, entered=entered, release=release).install(monkeypatch)
    async with asyncio.timeout(2):
        task = asyncio.create_task(
            reading.run(
                SessionId("alpha"),
                store=store,
                locks=locks,
            )
        )
        await entered.wait()
        pending = asyncio.create_task(
            canonical_read.run(SessionId("alpha"), store=store, locks=locks)
        )
        await asyncio.sleep(0)
        assert not pending.done() and locks.session("alpha").locked()
        other = await canonical_read.run(SessionId("beta"), store=store, locks=locks)
        assert other.state is not None and other.state.revision == 8
        release.set()
        assert (await task).history[0].content == "shown:own-a"
        canonical = await pending
        assert canonical.state is not None
        assert canonical.state.history.inputs[0].records[0].content == "own-a"
    assert not locks.session("alpha").locked()


async def test_cancellation_in_output_propagates_without_boundary_error_or_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    sample = projection_case("alpha", 3, "own")
    store.write_json("sessions/alpha/state.json", sample.canonical.document)
    install_decoder(monkeypatch, (sample.canonical,), locks, asyncio.Event())
    install_projection(monkeypatch, (sample,))
    entered, release = asyncio.Event(), asyncio.Event()
    transform = Present(locks, entered=entered, release=release).install(monkeypatch)
    async with asyncio.timeout(2):
        task = asyncio.create_task(
            reading.run(
                SessionId("alpha"),
                store=store,
                locks=locks,
            )
        )
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(transform.calls) == 1 and not locks.session("alpha").locked()
    assert store.read_json("sessions/alpha/state.json") == sample.canonical.document


async def test_missing_session_never_projects_or_presents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    transform = Present(locks).install(monkeypatch)
    with pytest.raises(SessionNotFoundError):
        await reading.run(
            SessionId("missing"),
            store=store,
            locks=locks,
        )
    assert transform.calls == [] and not (tmp_path / "sessions").exists()
    assert not locks.session("missing").locked()


async def test_projection_failure_precedes_presentation_and_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    sample = projection_case("alpha", 3, "own")
    store.write_json("sessions/alpha/state.json", sample.canonical.document)
    install_decoder(monkeypatch, (sample.canonical,), locks, asyncio.Event())
    transform = Present(locks).install(monkeypatch)

    def refuse(pipe: EventValidationPipe) -> EventValidationPipe:
        assert pipe.container.input is not None
        assert pipe.container.input.event.event_id == "event0"
        raise ValueError("synthetic event refusal")

    monkeypatch.setattr(EventValidationPipe, "validate_shape", refuse)
    with pytest.raises(ValueError, match="synthetic event refusal"):
        await reading.run(
            SessionId("alpha"),
            store=store,
            locks=locks,
        )
    assert transform.calls == [] and not locks.session("alpha").locked()


@pytest.mark.parametrize("mode", ["invisible", "recordless", "compacted-empty"])
async def test_input_anchor_not_projected_text_controls_undo_and_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: Literal["invisible", "recordless", "compacted-empty"],
) -> None:
    # session-schema.md explicitly changes source canUndo's projected-text semantics.
    # Its timeline floor also survives removal of the last retained undo anchor.
    fixture = textless_projection_case(mode)
    store, locks = FileStore(tmp_path), LockRegistry()
    store.write_json("sessions/alpha/state.json", fixture.canonical.document)
    install_decoder(monkeypatch, (fixture.canonical,), locks, asyncio.Event())
    install_projection(monkeypatch, (fixture,))
    transform = Present(locks).install(monkeypatch)
    result = await reading.run(
        SessionId("alpha"),
        store=store,
        locks=locks,
    )
    assert result.history == []
    assert result.can_undo is (mode != "compacted-empty")
    assert result.events == fixture.occurrences.events
    assert len(transform.calls) == 1
    assert transform.calls[0].history == [] and transform.calls[0].can_undo is result.can_undo
    assert store.read_json("sessions/alpha/state.json") == fixture.canonical.document
    assert not locks.session("alpha").locked()


async def test_core_presentation_is_identity_and_empty_text_stays_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = projection_case("alpha", 3, "   ")
    install_projection(monkeypatch, (sample,))
    projected = projecting.run(ProjectionInput(sample.canonical.state, ActorId("C1")))
    unchanged = deepcopy(projected)
    result = await presenting.run(projected)
    assert result is projected and result == unchanged
    assert result.history[0].content == "   "
