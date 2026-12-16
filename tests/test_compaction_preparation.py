"""Compaction preparation composed end to end (runner.py 3358..3538, S16 + S17 + S18).

The Historian call goes through the actual runtime model service and a scripted HTTP
transport; the history wire is a typed fake (the real codec is another phase). The former
before-commit step is the `prepare.assemble` seam, wrapped here the way a plugin would.
Progress sequences and counts come from the sealed S16/S18 observations: a success stops at
`before_commit`, a failure after the announcement is `[checking, summarizing(0/1),
failed(0/1)]`. No real provider, credentials or data.
"""

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from test_compaction_assemble import CREATED, encode
from test_historian_summary import ANA, REFERENCES, caller, reply, summary
from test_runtime_binding_connections import Store, runtime_for
from turn_publication_fakes import publication_case

from backend_logic.llm.call.contracts import CallError
from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.application.contracts import RecentTurnCount
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.prepare.assemble import run as assembling
from backend_logic.sessions.compaction.prepare.assemble.contracts import (
    Assembled,
    Before,
    Binding,
    Draft,
    HistoryEncoder,
)
from backend_logic.sessions.compaction.prepare.assemble.contracts import (
    Input as AssembleInput,
)
from backend_logic.sessions.compaction.prepare.contracts import Report, Trigger
from backend_logic.sessions.compaction.prepare.preparation import run as preparing
from backend_logic.sessions.compaction.prepare.preparation.contracts import Input, Prepared
from backend_logic.sessions.compaction.prepare.progress.contracts import Event
from backend_logic.sessions.compaction.prepare.progress.emitter import Emitter
from backend_logic.sessions.compaction.prepare.retention.contracts import Pressure
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.history import HistoryRecord, InputHistory
from backend_logic.world.characters.contracts import ActorId


class Collector:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def accept(self, event: Event) -> None:
        self.events.append(event)

    def trace(self) -> list[tuple[str, int, int]]:
        return [(item.stage, item.completed_units, item.total_units) for item in self.events]


def history(turns: int) -> InputHistory:
    template = publication_case("prep", compacted=False).initial.candidate.history.inputs[0]
    inputs = []
    for turn in range(1, turns + 1):
        item = replace(deepcopy(template), turn_number=turn)
        item.records = [HistoryRecord(ANA, f"public line {turn}", "speech", False, None, "cluster")]
        inputs.append(item)
    return InputHistory(0, inputs)


def initial(
    source: InputHistory | None = None,
    *,
    trigger: Trigger = "manual",
    keep: int = 5,
    pressure: Pressure | None = None,
) -> Input:
    return Input(
        SessionId("binding-session"),
        None,
        Binding("c000001", None, trigger, CREATED, 7, 0),
        Before(source if source is not None else history(10), "OLD"),
        "",
        REFERENCES,
        RecentTurnCount(keep),
        pressure,
        TokenCount(8192),
        TokenCount(300),
    )


def ok(received: list[httpx.Request]) -> httpx.MockTransport:
    def handle(item: httpx.Request) -> httpx.Response:
        received.append(item)
        return summary("The tavern opens.")

    return httpx.MockTransport(handle)


async def test_compaction_runs_the_whole_chain_and_stops_at_before_commit(tmp_path: Path) -> None:
    received: list[httpx.Request] = []
    sink = Collector()
    async with httpx.AsyncClient(transport=ok(received)) as client:
        out = await preparing.run(
            initial(),
            call=caller(runtime_for(Store(tmp_path), client), []),
            encode=encode,
            emitter=Emitter("c000001", sink),
        )
    assert isinstance(out, Prepared)
    assert sink.trace() == [
        ("checking", 0, 0),
        ("summarizing", 0, 1),
        ("model_completed", 1, 1),
        ("before_commit", 1, 1),
    ]
    assert [item.sequence for item in sink.events] == [1, 2, 3, 4]
    assert {item.operation_id for item in sink.events} == {"c000001"}
    assert sink.events[2].agent == "summarizer:world"
    assert (out.completed_units, out.total_units) == (1, 1)
    assert (
        out.assembled.result.cutoff_turn_number,
        out.assembled.result.evicted_records,
        out.assembled.result.kept_records,
    ) == (
        6,
        5,
        5,
    )
    assert out.assembled.state.story_summary == "The tavern opens."
    assert [item.turn_number for item in out.assembled.state.history.inputs] == [6, 7, 8, 9, 10]
    assert out.assembled.state.checkpoint.before_story_summary == "OLD"
    assert len(received) == 1


async def test_the_model_sees_only_the_evicted_public_turns(tmp_path: Path) -> None:
    source = history(10)
    source.inputs[1].records += [
        HistoryRecord(ANA, "secret thought", "thought", False, None, "cluster"),
        HistoryRecord(ANA, "whispered aside", "speech", False, [ANA], "whisper"),
    ]
    received: list[httpx.Request] = []
    async with httpx.AsyncClient(transport=ok(received)) as client:
        await preparing.run(
            initial(source),
            call=caller(runtime_for(Store(tmp_path), client), []),
            encode=encode,
            emitter=Emitter("c000001", None),
        )
    user = json.loads(received[0].content)["messages"][1]["content"]
    assert "public line 1" in user and "public line 5" in user
    assert "public line 6" not in user
    assert "secret thought" not in user and "whispered aside" not in user
    assert "C1" not in user


async def test_an_eviction_without_public_history_keeps_the_summary_with_zero_units(
    tmp_path: Path,
) -> None:
    # Every evicted record is a whisper or a thought: the Historian has nothing to fold.
    source = history(10)
    for item in source.inputs[:5]:
        item.records = [
            HistoryRecord(ANA, "whispered aside", "speech", False, [ANA], "whisper"),
            HistoryRecord(ANA, "secret thought", "thought", False, None, "cluster"),
        ]
    received: list[httpx.Request] = []
    sink = Collector()
    async with httpx.AsyncClient(transport=ok(received)) as client:
        out = await preparing.run(
            initial(source),
            call=caller(runtime_for(Store(tmp_path), client), []),
            encode=encode,
            emitter=Emitter("c000001", sink),
        )
    assert isinstance(out, Prepared)
    assert received == []
    assert sink.trace() == [("checking", 0, 0), ("summarizing", 0, 0), ("before_commit", 0, 0)]
    assert out.assembled.state.story_summary == "OLD"
    assert out.assembled.result.evicted_records == 10


async def test_small_history_is_skipped_without_a_request(tmp_path: Path) -> None:
    def forbidden(_: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may be sent")

    sink = Collector()
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        out = await preparing.run(
            initial(history(3), keep=200),
            call=caller(runtime_for(Store(tmp_path), client), []),
            encode=encode,
            emitter=Emitter("c000001", sink),
        )
    assert out == Report(
        "not_needed",
        "manual",
        "History smaller than the retained window.",
        None,
        None,
        TokenCount(8192),
        0,
    )
    assert sink.trace() == [("checking", 0, 0), ("skipped", 0, 0)]
    assert sink.events[1].result == out


async def test_automatic_pressure_shrinks_the_window_and_reports_the_measurement(
    tmp_path: Path,
) -> None:
    measured = Pressure(EstimatedTokens(120), TokenCount(100))
    async with httpx.AsyncClient(transport=ok([])) as client:
        out = await preparing.run(
            initial(trigger="automatic", keep=200, pressure=measured),
            call=caller(runtime_for(Store(tmp_path), client), []),
            encode=encode,
            emitter=Emitter("c000001", None),
        )
    assert isinstance(out, Prepared)
    assert (
        out.assembled.result.cutoff_turn_number == 6
        and out.assembled.state.entry.trigger == "automatic"
    )
    assert (out.assembled.result.estimated_context, out.assembled.result.threshold) == (120, 100)


def wrap_assembly(monkeypatch: pytest.MonkeyPatch, change: Callable[[Draft], Draft]) -> list[Draft]:
    """Install a wrapper at the former compaction.before_commit seam (plugin-seams.md)."""
    seen: list[Draft] = []
    core = assembling.run

    def wrapped(initial: AssembleInput, *, encode: HistoryEncoder) -> Assembled:
        seen.append(deepcopy(initial.draft))
        return core(replace(initial, draft=change(initial.draft)), encode=encode)

    monkeypatch.setattr(assembling, "run", wrapped)
    return seen


async def test_assembly_seam_receives_the_draft_and_may_replace_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = wrap_assembly(monkeypatch, lambda draft: Draft(draft.history, "HOOKED"))
    source = initial()
    async with httpx.AsyncClient(transport=ok([])) as client:
        out = await preparing.run(
            source,
            call=caller(runtime_for(Store(tmp_path), client), []),
            encode=encode,
            emitter=Emitter("c000001", None),
        )
    assert isinstance(out, Prepared)
    assert seen[0].story_summary == "The tavern opens."
    assert [item.turn_number for item in seen[0].history.inputs] == [6, 7, 8, 9, 10]
    assert source.before.story_summary == "OLD"
    assert out.assembled.state.story_summary == "HOOKED"
    assert out.assembled.state.checkpoint.before_story_summary == "OLD"


async def test_a_failed_model_call_reports_failed_and_reraises(tmp_path: Path) -> None:
    sink = Collector()
    sleeps: list[float] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: reply("not json"))
    ) as client:
        with pytest.raises(CallError):
            await preparing.run(
                initial(),
                call=caller(runtime_for(Store(tmp_path), client), sleeps),
                encode=encode,
                emitter=Emitter("c000001", sink),
            )
    assert sink.trace() == [("checking", 0, 0), ("summarizing", 0, 1), ("failed", 0, 1)]
    assert sink.events[-1].error_type == "CallError"


async def test_a_failing_assembly_wrapper_reports_failed_after_the_model_unit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(draft: Draft) -> Draft:
        raise RuntimeError("plugin says: secret summary")

    wrap_assembly(monkeypatch, broken)
    sink = Collector()
    async with httpx.AsyncClient(transport=ok([])) as client:
        with pytest.raises(RuntimeError, match="plugin says"):
            await preparing.run(
                initial(),
                call=caller(runtime_for(Store(tmp_path), client), []),
                encode=encode,
                emitter=Emitter("c000001", sink),
            )
    assert sink.trace()[-2:] == [("before_commit", 1, 1), ("failed", 1, 1)]
    assert sink.events[-1].error_type == "RuntimeError"
    assert all("secret" not in repr(item) for item in sink.events)


async def test_an_unpublishable_draft_fails_the_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrap_assembly(monkeypatch, lambda draft: Draft(InputHistory(2, []), draft.story_summary))
    sink = Collector()
    async with httpx.AsyncClient(transport=ok([])) as client:
        with pytest.raises(ValueError, match="turn number"):
            await preparing.run(
                initial(),
                call=caller(runtime_for(Store(tmp_path), client), []),
                encode=encode,
                emitter=Emitter("c000001", sink),
            )
    assert sink.trace()[-1] == ("failed", 1, 1)


async def test_an_unknown_author_fails_before_any_request_but_after_the_announcement(
    tmp_path: Path,
) -> None:
    source = history(10)
    source.inputs[0].records[0].speaker = ActorId("C9")
    sink = Collector()

    def forbidden(_: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may be sent")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(ValueError, match="Unknown canonical actor reference"):
            await preparing.run(
                initial(source),
                call=caller(runtime_for(Store(tmp_path), client), []),
                encode=encode,
                emitter=Emitter("c000001", sink),
            )
    assert sink.trace() == [("checking", 0, 0), ("summarizing", 0, 1), ("failed", 0, 1)]


async def test_no_sink_means_no_events_and_no_failure(tmp_path: Path) -> None:
    async with httpx.AsyncClient(transport=ok([])) as client:
        out = await preparing.run(
            initial(),
            call=caller(runtime_for(Store(tmp_path), client), []),
            encode=encode,
            emitter=Emitter("c000001", None),
        )
    assert isinstance(out, Prepared)
