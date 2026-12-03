"""Real load/projection/presentation runs; finite admission/projection, no SDK/runtime claim."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import pytest
from reader_projection_fakes import (
    install_projection,
    projection_case,
    textless_projection_case,
)
from session_state_fakes import install_decoder

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.presentation.contracts import OutputContext, OutputTexts
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.reader.present.pipeline import Pipe as PresentPipe
from backend_logic.sessions.reader.project import run as projecting
from backend_logic.sessions.reader.project.contracts import Input as ProjectionInput
from backend_logic.sessions.reader.read import run as reading
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.read import run as canonical_read
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.events.validate.pipeline import Pipe as EventValidationPipe

type Mode = Literal["normal", "mutate_keys", "viewer", "operation", "erase", "fail"]


@dataclass
class Filter:
    locks: LockRegistry
    mode: Mode = "normal"
    entered: asyncio.Event | None = None
    release: asyncio.Event | None = None
    calls: list[tuple[OutputTexts, OutputContext]] = field(default_factory=list)

    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        assert self.locks.session(context.state.session_id).locked()
        self.calls.append((deepcopy(initial), context))
        if self.entered is not None:
            self.entered.set()
        if self.release is not None:
            await self.release.wait()
        match self.mode:
            case "mutate_keys":
                initial.texts.clear()
                return initial
            case "viewer":
                return OutputTexts(initial.operation, ActorId("C2"), initial.texts)
            case "operation":
                return OutputTexts("history", initial.viewer_id, initial.texts)
            case "erase":
                return OutputTexts(
                    initial.operation, initial.viewer_id, dict.fromkeys(initial.texts, "")
                )
            case "fail":
                raise RuntimeError("private-provider-error")
            case "normal":
                return OutputTexts(
                    initial.operation,
                    initial.viewer_id,
                    {
                        key: f"shown:{value}" if value.strip() else value
                        for key, value in initial.texts.items()
                    },
                )


async def test_source_shaped_states_cross_real_runs_and_selected_text_boundary(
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
    transform = Filter(locks)
    result = await reading.run(
        SessionId("alpha"),
        store=store,
        locks=locks,
        output_filter=transform,
        new_operation_id=lambda: "operation-alpha",
    )
    other = await reading.run(
        SessionId("beta"),
        store=store,
        locks=locks,
        output_filter=transform,
        new_operation_id=lambda: "operation-beta",
    )
    assert result.history[0].content == "shown:own-a"
    assert other.history[0].content == "shown:own-b"
    assert (result.revision, other.revision) == (3, 8)
    assert result.events == alpha.occurrences.events
    assert result.pending_decisions == alpha.decisions
    assert result.actors[1].label == "an unfamiliar person"
    assert result.can_undo and result.compaction_depth == 0
    assert "other-private" not in repr(result) and "Bea" not in repr(result)
    assert [call.texts for call, _ in transform.calls] == [
        {"history/0/content": "own-a"},
        {"history/0/content": "own-b"},
    ]
    assert [context.turn_number for _, context in transform.calls] == [2, 2]
    assert [context.operation_id for _, context in transform.calls] == [
        "operation-alpha",
        "operation-beta",
    ]
    assert transform.calls[0][1].state.history.inputs[-1].records[0].content == "other-private"
    result.scene.present_characters.clear()
    result.history[0].content = "client edit"
    assert store.read_json("sessions/alpha/state.json") == alpha.canonical.document
    assert alpha.scene.present_characters == ["Ada", "an unfamiliar person"]
    assert alpha.history[0].content == "own-a"
    assert not locks.session("alpha").locked()


@pytest.mark.parametrize("mode", ["mutate_keys", "viewer", "operation", "erase", "fail"])
async def test_transform_rejection_does_not_replay_or_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: Mode
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    sample = projection_case("alpha", 3, "own")
    store.write_json("sessions/alpha/state.json", sample.canonical.document)
    install_decoder(monkeypatch, (sample.canonical,), locks, asyncio.Event())
    install_projection(monkeypatch, (sample,))
    transform = Filter(locks, mode)
    with pytest.raises(BoundaryError) as captured:
        await reading.run(
            SessionId("alpha"),
            store=store,
            locks=locks,
            output_filter=transform,
            new_operation_id=lambda: "not-retained",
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
    transform = Filter(locks, entered=entered, release=release)
    async with asyncio.timeout(2):
        task = asyncio.create_task(
            reading.run(
                SessionId("alpha"),
                store=store,
                locks=locks,
                output_filter=transform,
                new_operation_id=lambda: "operation",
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
    transform = Filter(locks, entered=entered, release=release)
    async with asyncio.timeout(2):
        task = asyncio.create_task(
            reading.run(
                SessionId("alpha"),
                store=store,
                locks=locks,
                output_filter=transform,
                new_operation_id=lambda: "operation",
            )
        )
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(transform.calls) == 1 and not locks.session("alpha").locked()
    assert store.read_json("sessions/alpha/state.json") == sample.canonical.document


async def test_missing_session_never_projects_or_filters(tmp_path: Path) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    transform = Filter(locks)
    with pytest.raises(SessionNotFoundError):
        await reading.run(
            SessionId("missing"),
            store=store,
            locks=locks,
            output_filter=transform,
            new_operation_id=lambda: "unused",
        )
    assert transform.calls == [] and not (tmp_path / "sessions").exists()
    assert not locks.session("missing").locked()


async def test_projection_failure_precedes_filter_and_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, locks = FileStore(tmp_path), LockRegistry()
    sample = projection_case("alpha", 3, "own")
    store.write_json("sessions/alpha/state.json", sample.canonical.document)
    install_decoder(monkeypatch, (sample.canonical,), locks, asyncio.Event())
    transform = Filter(locks)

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
            output_filter=transform,
            new_operation_id=lambda: "unused",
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
    transform = Filter(locks)
    result = await reading.run(
        SessionId("alpha"),
        store=store,
        locks=locks,
        output_filter=transform,
        new_operation_id=lambda: "no-text",
    )
    assert result.history == []
    assert result.can_undo is (mode != "compacted-empty")
    assert result.events == fixture.occurrences.events
    assert len(transform.calls) == 1
    texts, context = transform.calls[0]
    assert texts.texts == {}
    assert context.turn_number == context.state.history.current_turn_number == 2
    assert context.state.history.compacted_through == (2 if mode == "compacted-empty" else 0)
    assert store.read_json("sessions/alpha/state.json") == fixture.canonical.document
    assert not locks.session("alpha").locked()


async def test_materialization_requires_render_and_empty_text_stays_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample, locks = projection_case("alpha", 3, "   "), LockRegistry()
    install_projection(monkeypatch, (sample,))
    projected = projecting.run(ProjectionInput(sample.canonical.state, ActorId("C1")))
    pipe = PresentPipe.get(projected).select_texts()
    async with locks.session("alpha"):
        await pipe.transform(
            output_filter=Filter(locks),
            context=OutputContext(sample.canonical.state, 2, "operation"),
        )
    with pytest.raises(RuntimeError, match="completed rendering"):
        pipe.materialize()
    result = pipe.render().materialize()
    assert result.history[0].content == "   "
    assert result.events == projected.events
