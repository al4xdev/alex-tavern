"""Actual S16 checkpoint counter and progress events (runner.py 3358..3386, sessions.py 107).

Transcribed from segment16-result-01.json, SHA256
54da202ae856a1a92fe08d5f016a964c8fed71713ea6969ae11fa8889f76f8ef: cases 1, 3, 11, 12 and 18.
Case 18 is NOT reproduced: the Source also counted "c+7", "c1_0" and "c-5" through int();
D counts ASCII digits only (diagnostic below, declared divergence, unreachable because
nothing writes such names).
No Source imports, execution, helpers or runtime paths are needed by tests.
"""

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.prepare.checkpoint_id import run as numbering
from backend_logic.sessions.compaction.prepare.checkpoint_id.contracts import Input
from backend_logic.sessions.compaction.prepare.contracts import Report
from backend_logic.sessions.compaction.prepare.progress.contracts import Event
from backend_logic.sessions.compaction.prepare.progress.emitter import Emitter


class SyntheticSummarizerHalt(BaseException):
    pass


class Recording:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def accept(self, event: Event) -> None:
        self.events.append(event)


def test_counter_ignores_non_numeric_names_and_skips_to_highest_plus_one() -> None:
    # Case 12: c000003, c000001 and cabc -> c000004.
    names = ("compaction.c000003.json", "compaction.c000001.json", "compaction.cabc.json")
    assert numbering.run(Input(names)) == "c000004"
    assert numbering.run(Input(())) == "c000001"


def test_counter_diagnostic_strict_digits_unlike_source_int_quirks() -> None:
    # Source case 18 gave c000011 from c000002, c+7, c1_0, c-5; D sees only c000002.
    names = (
        "compaction.c000002.json",
        "compaction.c+7.json",
        "compaction.c1_0.json",
        "compaction.c-5.json",
        "compaction.cabc.json",
        "other.c000009.json",
    )
    assert numbering.run(Input(names)) == "c000003"


def test_actual_s16_skipped_progress_carries_the_report() -> None:
    # Case 1: manual, small history, undo depth 2, context_max 8192.
    sink = Recording()
    emitter = Emitter("c000001", sink)
    report = Report(
        "not_needed",
        "manual",
        "History smaller than the retained window.",
        None,
        None,
        TokenCount(8192),
        2,
    )
    emitter.emit("checking", 0, 0)
    emitter.emit("skipped", 0, 0, result=report)
    assert sink.events == [
        Event("c000001", 1, "checking", 0, 0, None, None, None),
        Event("c000001", 2, "skipped", 0, 0, None, report, None),
    ]
    assert sink.events[1].result is report


def test_actual_s16_failed_progress_keeps_only_the_error_type() -> None:
    # Case 3: summarizing 0/1 then failed 0/1 with the type name and nothing else.
    sink = Recording()
    emitter = Emitter("c000001", sink)
    emitter.emit("checking", 0, 0)
    emitter.emit("summarizing", 0, 1)
    emitter.emit("failed", 0, 1, error=SyntheticSummarizerHalt("private summary text"))
    assert sink.events == [
        Event("c000001", 1, "checking", 0, 0, None, None, None),
        Event("c000001", 2, "summarizing", 0, 1, None, None, None),
        Event("c000001", 3, "failed", 0, 1, None, None, "SyntheticSummarizerHalt"),
    ]
    assert "private summary text" not in repr(sink.events)


def test_actual_s16_without_a_sink_nothing_is_emitted() -> None:
    # Case 11: progress=None is silent and raises nothing, the sequence stays at 0.
    emitter = Emitter("c000001", None)
    emitter.emit("checking", 0, 0)
    emitter.emit(
        "skipped",
        0,
        0,
        result=Report(
            "not_needed", "manual", "x", EstimatedTokens(1), TokenCount(2), TokenCount(3), 0
        ),
    )
    assert emitter.sequence == 0
