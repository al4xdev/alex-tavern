"""S12 wiring rehearsal: real S11, only the unfinished history leaf is fake."""

from copy import deepcopy
from pathlib import Path
from typing import Literal, Self

import pytest
from local_capture_fakes import LocalCase, local_state, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.user.history import run as rendering
from backend_logic.roles.director.prompts.user.history.contracts import (
    HistoryEntry,
    Input,
    UserHistory,
)
from backend_logic.roles.director.prompts.user.history.pipeline import Pipe as RolePipe
from backend_logic.roles.director.prompts.user.prepare.contracts import GlobalHistory
from backend_logic.sessions.compaction.automatic.probe.user.history import run as probing
from backend_logic.sessions.compaction.automatic.probe.user.history.pipeline import (
    Pipe as ProbePipe,
)
from backend_logic.sessions.compaction.automatic.probe.user.prefix import run as prefixing
from backend_logic.sessions.compaction.automatic.probe.user.prefix.contracts import PrefixProbe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry


class LeafError(RuntimeError):
    pass


@pytest.mark.parametrize(
    ("case", "directives", "system_golden", "prefix_golden", "failure"),
    (
        ("no-front", "", "base", "globalboth", None),
        ("populated-control", "", "base", "localA", None),
        ("forced-other", "", "base", "localB", None),
        ("skip-first", "", "base", "localB", None),
        ("enriched-no-front", "", "single", "globalabsent", None),
        ("enriched-focused-A", "", "base", "localA", None),
        ("mixed-focused-B", "Synthetic private direction", "mixed", "mixed", None),
        ("populated-control", "", "base", "localA", None),
        ("populated-control", " \t\n", "base", "localA", None),
        ("populated-control", " \tSynthetic wrapped direction \n", "wrapped", "localA", None),
        ("no-front", "", "base", "globalboth", "prefix"),
        ("populated-control", "", "base", "localA", "history"),
    ),
)
async def test_connected_history_rehearsal(
    case: LocalCase,
    directives: str,
    system_golden: str,
    prefix_golden: str,
    failure: Literal["prefix", "history"] | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    drafts: list[InputDraft] = []
    prefixes: list[PrefixProbe] = []
    prefix_lines_before: list[tuple[str, ...]] = []
    inputs: list[Input] = []
    products: list[UserHistory] = []
    real_prefix = prefixing.run

    def prefix(initial: InputDraft) -> PrefixProbe:
        calls.append("prefix")
        drafts.append(initial)
        if failure == "prefix":
            raise LeafError("prefix")
        result = real_prefix(initial)
        prefixes.append(result)
        prefix_lines_before.append(tuple(result.prefix.lines))
        return result

    class FakeHistory(RolePipe):
        def copy_history(self) -> Self:
            initial = self.container.input
            assert initial is not None
            calls.append("copy")
            inputs.append(initial)
            if failure == "history":
                raise LeafError("history")
            if isinstance(initial.history, GlobalHistory):
                self.container.entries = tuple(
                    HistoryEntry(
                        item.turn_number,
                        record.speaker,
                        record.content_type,
                        record.content,
                        None if record.audience is None else tuple(record.audience),
                    )
                    for item in initial.history.inputs.inputs
                    for record in item.records
                )
            else:
                self.container.entries = tuple(
                    HistoryEntry(
                        row.turn_number,
                        row.record.speaker,
                        row.record.content_type,
                        row.record.content,
                        row.record.audience,
                    )
                    for row in initial.history.rows
                )
            self.container.lines = initial.prefix.lines
            self.container.stage = "copied"
            return self

        def render_history(self) -> Self:
            assert self.container.lines is not None and self.container.entries is not None
            calls.append("history")
            self.container.lines.append(f"rehearsed:rows={len(self.container.entries)}")
            self.container.stage = "history"
            return self

        def render_events(self) -> Self:
            initial = self.container.input
            assert initial is not None and self.container.lines is not None
            calls.append("events")
            scope = "global" if isinstance(initial.history, GlobalHistory) else "local"
            self.container.lines.append(f"rehearsed:events={scope}:{len(initial.event_lines)}")
            self.container.stage = "events"
            products.append(UserHistory(self.container.lines))
            return self

    monkeypatch.setattr(prefixing, "run", prefix)
    monkeypatch.setattr(rendering, "Pipe", FakeHistory)
    state = local_state(case)
    state.narrator_directives = directives
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    async with lock:
        initial = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s12-rehearsal",
        )
        draft = drafting.run(DraftInput(initial, None))
        draft_before = deepcopy(draft)
        if failure is not None:
            with pytest.raises(LeafError, match=failure):
                probing.run(draft)
            assert not products
            assert calls == (["prefix"] if failure == "prefix" else ["prefix", "copy"])
        else:
            result = probing.run(draft)
            assert calls == ["prefix", "copy", "history", "events"]
            assert result.prefix is prefixes[0]
            assert result.history.lines is prefixes[0].prefix.lines
            assert result.history.lines is products[0].lines
            handed = inputs[0]
            prepared = prefixes[0].forced.prepared
            context = prepared.context
            assert handed.prefix is prefixes[0].prefix
            assert handed.references is context.references
            assert handed.history is context.history
            assert handed.event_lines is context.event_lines
            fixtures = Path(__file__).parent / "fixtures"
            expected_prefix = (
                (fixtures / "director_user_s11" / f"{prefix_golden}.txt")
                .read_text(encoding="utf-8")
                .split("\n")
            )
            assert list(prefix_lines_before[0]) == expected_prefix
            expected_rows = 1 if case == "skip-first" else (8 if case == "mixed-focused-B" else 2)
            expected_scope = "global" if isinstance(context.history, GlobalHistory) else "local"
            assert result.history.lines == [
                *expected_prefix,
                f"rehearsed:rows={expected_rows}",
                f"rehearsed:events={expected_scope}:{len(context.event_lines)}",
            ]
            assert result.prefix.forced.forced.public_reference == (
                "Synthetic Bo" if case in {"forced-other", "mixed-focused-B"} else None
            )
            assert prepared.system.system == (
                fixtures / "director_system_s8" / f"{system_golden}.txt"
            ).read_text(encoding="utf-8")
        assert drafts == [draft] and drafts[0] is draft
        assert state == before and draft == draft_before and lock.locked()
        assert trace == ["submitted", "filter", "effective"]
    assert not lock.locked()


def test_incomplete_history_compositions() -> None:
    pipe = ProbePipe()
    with pytest.raises(RuntimeError, match="isolated input draft"):
        pipe.prepare_prefix()
    with pytest.raises(RuntimeError, match="actual prefix probe"):
        pipe.render_history()
    with pytest.raises(RuntimeError, match="has not completed"):
        pipe.materialize()
    role = RolePipe()
    with pytest.raises(RuntimeError, match="has not completed"):
        role.materialize()
    role.container.lines = ["partial"]
    with pytest.raises(RuntimeError, match="has not completed"):
        role.materialize()
