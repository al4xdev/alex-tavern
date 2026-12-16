"""Actual S16 retention outcomes (runner.py 3388..3434) for the sealed Source cases.

Transcribed from segment16-result-01.json, SHA256
54da202ae856a1a92fe08d5f016a964c8fed71713ea6969ae11fa8889f76f8ef (18 cases, 0 requests).
Only the cases whose outcome depends on retention are here: adaptation needs an automatic
trigger, an estimate STRICTLY above the threshold, a history no longer than the window and
longer than 8 turns, then shrinks to max(4, turns // 2). The skip status is
`blocked_by_retention_window` only for an automatic run that was measured.
The Source counts distinct turns; here one input is one turn, so the shapes are the same.
No Source imports, execution, helpers or runtime paths are needed by tests.
"""

from copy import deepcopy
from dataclasses import replace

import pytest
from turn_publication_fakes import publication_case

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.application.contracts import RecentTurnCount
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.prepare.contracts import SkipStatus, Trigger
from backend_logic.sessions.compaction.prepare.retention import run as retaining
from backend_logic.sessions.compaction.prepare.retention.contracts import (
    Input,
    Pressure,
    Retained,
    Skipped,
)
from backend_logic.sessions.state.history import InputHistory

REASON = "History smaller than the retained window."


def history(turns: int) -> InputHistory:
    template = publication_case("retention", compacted=False, recordless=True).initial.candidate
    base = template.history.inputs[0]
    return InputHistory(
        0, [replace(deepcopy(base), turn_number=turn) for turn in range(1, turns + 1)]
    )


def pressure(estimated: int, threshold: int) -> Pressure:
    return Pressure(EstimatedTokens(estimated), TokenCount(threshold))


@pytest.mark.parametrize(
    ("label", "trigger", "turns", "keep", "measured", "status"),
    (
        ("manual_small", "manual", 3, 200, None, "not_needed"),
        ("auto_equal", "automatic", 10, 200, pressure(100, 100), "blocked_by_retention_window"),
        ("auto_n8", "automatic", 8, 200, pressure(101, 100), "blocked_by_retention_window"),
        ("empty_history", "automatic", 0, 200, pressure(50, 100), "blocked_by_retention_window"),
        ("auto_no_estimate", "automatic", 10, 200, None, "not_needed"),
        ("manual_with_estimates", "manual", 10, 200, pressure(101, 100), "not_needed"),
    ),
)
def test_actual_s16_skips(
    label: str,
    trigger: Trigger,
    turns: int,
    keep: int,
    measured: Pressure | None,
    status: SkipStatus,
) -> None:
    source = history(turns)
    before = deepcopy(source)
    result = retaining.run(Input(source, trigger, RecentTurnCount(keep), measured))
    assert result == Skipped(status, REASON), label
    assert source == before


@pytest.mark.parametrize(
    ("label", "trigger", "turns", "keep", "measured", "window", "adapted", "cutoff"),
    (
        ("auto_adapt_10", "automatic", 10, 200, pressure(101, 100), 5, True, 6),
        ("auto_n9", "automatic", 9, 200, pressure(101, 100), 4, True, 6),
        ("auto_n20", "automatic", 20, 200, pressure(101, 100), 10, True, 11),
        ("auto_keep3_no_adapt", "automatic", 6, 3, pressure(101, 100), 3, False, 4),
        ("manual_keep3", "manual", 6, 3, None, 3, False, 4),
        ("auto_keep3_n12_no_adapt", "automatic", 12, 3, pressure(101, 100), 3, False, 10),
        ("auto_keep_equals_n_adapts", "automatic", 10, 10, pressure(101, 100), 5, True, 6),
    ),
)
def test_actual_s16_retained_window(
    label: str,
    trigger: Trigger,
    turns: int,
    keep: int,
    measured: Pressure | None,
    window: int,
    adapted: bool,
    cutoff: int,
) -> None:
    source = history(turns)
    before = deepcopy(source)
    result = retaining.run(Input(source, trigger, RecentTurnCount(keep), measured))
    assert isinstance(result, Retained), label
    assert (result.keep_recent, result.adapted) == (window, adapted)
    cut = result.partition
    assert cut.cutoff_turn_number == cutoff and cut.max_turn_number == turns
    assert [item.turn_number for item in cut.evicted] == list(range(1, cutoff))
    assert [item.turn_number for item in cut.kept.inputs] == list(range(cutoff, turns + 1))
    assert cut.kept.compacted_through == cutoff - 1
    assert source == before
