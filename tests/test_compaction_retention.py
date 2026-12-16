"""D-only diagnostics for retention; NOT Source differential fixtures.

The sealed S16 run never exercised a zero window or a broken timeline (config admission
rejects the first; the Source would silently evict nothing for it, which D refuses), nor
calling stages out of order. These tests make no reachability claim.
"""

from copy import deepcopy
from dataclasses import replace

import pytest
from turn_publication_fakes import publication_case

from backend_logic.runtime.config.application.contracts import RecentTurnCount
from backend_logic.sessions.compaction.prepare.retention import run as retaining
from backend_logic.sessions.compaction.prepare.retention.contracts import Input
from backend_logic.sessions.compaction.prepare.retention.pipeline import Pipe
from backend_logic.sessions.state.history import InputHistory


def timeline(turns: int) -> InputHistory:
    base = publication_case("retention-diagnostic", compacted=False, recordless=True)
    first = base.initial.candidate.history.inputs[0]
    return InputHistory(
        0, [replace(deepcopy(first), turn_number=turn) for turn in range(1, turns + 1)]
    )


def test_zero_window_is_rejected_instead_of_evicting_nothing() -> None:
    with pytest.raises(ValueError, match="at least one"):
        retaining.run(Input(timeline(3), "manual", RecentTurnCount(0), None))


def test_broken_timeline_is_rejected_before_any_window_math() -> None:
    broken = timeline(3)
    broken.inputs[1] = replace(broken.inputs[1], turn_number=7)
    with pytest.raises(ValueError, match="contiguous"):
        retaining.run(Input(broken, "manual", RecentTurnCount(2), None))


def test_stages_cannot_be_skipped_or_repeated() -> None:
    initial = Input(timeline(3), "manual", RecentTurnCount(2), None)
    with pytest.raises(RuntimeError):
        Pipe.get(initial).partition()
    with pytest.raises(RuntimeError):
        Pipe.get(initial).materialize()
    with pytest.raises(RuntimeError):
        Pipe.get(initial).select_window().select_window()
    with pytest.raises(RuntimeError):
        Pipe.get(initial).select_window().materialize()
