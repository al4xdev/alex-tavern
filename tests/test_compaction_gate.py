"""D-only diagnostics for the gate stages, NOT Source differential fixtures.

The sealed S15 run never exercised: `bool` budgets, a preparer that returns a Report of its
own (the Source `_prepare_compaction` also returns skipped dicts), or calling stages out of
order. These tests make no reachability claim.
"""

import pytest

from backend_logic.llm.request.contracts import Message
from backend_logic.runtime.config.application.contracts import ThresholdPercent
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.automatic.gate import run as gating
from backend_logic.sessions.compaction.automatic.gate.contracts import (
    Input,
    Preparation,
    PrepareRequest,
    StatusRecord,
)
from backend_logic.sessions.compaction.automatic.gate.pipeline import Pipe
from backend_logic.sessions.state.contracts import SessionId


class FixedProbe:
    def build(self) -> tuple[Message, ...]:
        return (Message("system", "abcd" * 10), Message("user", "efgh" * 10))


class NeverPrepares:
    async def prepare(self, request: PrepareRequest) -> Preparation:
        raise AssertionError("below the threshold must not prepare")


class DiscardLog:
    def record(self, status: StatusRecord) -> None:
        raise AssertionError("no record expected")


def policy(context_max: int) -> Input:
    return Input(
        SessionId("synthetic"),
        3,
        True,
        TokenCount(context_max),
        TokenCount(10),
        ThresholdPercent(100),
        2,
    )


async def test_report_carries_the_undo_depth_and_budget() -> None:
    # 80 chars // 4 = 20, plus 10 reserved = 30 against a threshold of 1000.
    class Recording:
        def __init__(self) -> None:
            self.records: list[StatusRecord] = []

        def record(self, status: StatusRecord) -> None:
            self.records.append(status)

    log = Recording()
    result = await gating.run(
        policy(1000), probe=FixedProbe(), preparer=NeverPrepares(), status_log=log
    )
    assert result.__class__.__name__ == "Report"
    assert len(log.records) == 1 and log.records[0].turn_number == 3
    assert log.records[0].estimated_context == 30


def test_stages_cannot_be_skipped_or_repeated() -> None:
    with pytest.raises(RuntimeError):
        Pipe.get(policy(100)).assess(probe=FixedProbe())
    with pytest.raises(RuntimeError):
        Pipe.get(policy(100)).below_threshold()
    with pytest.raises(RuntimeError):
        Pipe.get(policy(100)).select_policy().select_policy()
    with pytest.raises(RuntimeError):
        Pipe.get(policy(100)).materialize()


async def test_prepare_and_not_needed_are_exclusive() -> None:
    reached = Pipe.get(policy(30)).select_policy().assess(probe=FixedProbe())
    assert not reached.below_threshold()
    with pytest.raises(RuntimeError):
        reached.report_not_needed(status_log=DiscardLog())
    below = Pipe.get(policy(31)).select_policy().assess(probe=FixedProbe())
    assert below.below_threshold()
    with pytest.raises(RuntimeError):
        await below.prepare(preparer=NeverPrepares(), status_log=DiscardLog())
