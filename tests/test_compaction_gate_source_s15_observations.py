"""Actual S15 gate outcomes (runner.py 1601..1716) over the real S14 probe messages.

Eight cases transcribed from the sealed Source segment15-result-02.json, SHA256
cc15ff6aa67d3cb448cb996b507aaaba7e6b83fc676b17f6bb0cb35b9509de19. The estimate 6269 is
(14226 system + 2661 user chars) // 4 + 2048 reserved output, measured by the real
DraftProbe over the populated-control fixture, not a constant of this test. The Source only
replaced `_prepare_compaction`; here the same seam is the `Preparer` port. Disabled and the
non-integer budget both end before the probe is built (here `context_max=None`).
No Source imports, execution, helpers or runtime paths are needed by tests.
"""

from copy import deepcopy

import pytest
from local_capture_fakes import LocalCase, local_state, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.llm.request.contracts import Message
from backend_logic.runtime.config.application.contracts import ThresholdPercent
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.automatic.assess.contracts import Disabled
from backend_logic.sessions.compaction.automatic.gate import run as gating
from backend_logic.sessions.compaction.automatic.gate.contracts import (
    Failure,
    Input,
    Output,
    Preparation,
    PrepareRequest,
    StatusRecord,
)
from backend_logic.sessions.compaction.automatic.probe.messages.port import DraftProbe
from backend_logic.sessions.compaction.prepare.contracts import Report
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry

MARKER = "SECRET-SUMMARY-MARKER"
STEP = 5
BELOW = "Estimated context remains below the threshold."
FAILED = "Automatic compaction failed before commit."


class SyntheticCompactionError(Exception):
    pass


class CountingProbe:
    def __init__(self, draft: InputDraft) -> None:
        self.inner = DraftProbe(draft)
        self.builds = 0

    def build(self) -> tuple[Message, ...]:
        self.builds += 1
        return self.inner.build()


class RecordingPreparer:
    def __init__(self, answer: Report, raises: bool) -> None:
        self.answer, self.raises = answer, raises
        self.requests: list[PrepareRequest] = []

    async def prepare(self, request: PrepareRequest) -> Preparation:
        self.requests.append(request)
        if self.raises:
            raise SyntheticCompactionError(f"synthetic summarizer failure carrying {MARKER}")
        return self.answer


class RecordingLog:
    def __init__(self) -> None:
        self.records: list[StatusRecord] = []

    def record(self, status: StatusRecord) -> None:
        self.records.append(status)


def policy(
    context_max: int | None,
    *,
    output: int = 2048,
    percent: int = 80,
    enabled: bool = True,
) -> Input:
    return Input(
        SessionId("segment14-populated-control"),
        STEP,
        enabled,
        None if context_max is None else TokenCount(context_max),
        TokenCount(output),
        ThresholdPercent(percent),
        0,
    )


@pytest.mark.parametrize(
    ("label", "initial", "branch", "estimated", "threshold"),
    (
        ("below", policy(8192), "below", 6269, 6553),
        ("equal", policy(6269, percent=100), "prepare", 6269, 6269),
        ("above", policy(4096), "prepare", 6269, 3276),
        ("failed", policy(4096), "raised", 6269, 3276),
        ("percent_truncation", policy(8191, percent=33), "prepare", 6269, 2703),
        ("max_tokens_override", policy(8192, output=512), "below", 4733, 6553),
        ("disabled", policy(8192, enabled=False), "none", 0, 0),
        ("context_max_not_int", policy(None), "none", 0, 0),
    ),
)
async def test_actual_s15_gate(
    label: str,
    initial: Input,
    branch: str,
    estimated: int,
    threshold: int,
) -> None:
    case: LocalCase = "populated-control"
    state = local_state(case)
    state.narrator_directives = ""
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    async with lock:
        prepared = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s15-observation",
        )
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)
        probe = CountingProbe(draft)
        answer = Report(
            "not_needed",
            "automatic",
            "synthetic preparer answer",
            EstimatedTokens(1),
            TokenCount(2),
            TokenCount(3),
            0,
        )
        preparer = RecordingPreparer(answer, branch == "raised")
        log = RecordingLog()
        result: Output = await gating.run(initial, probe=probe, preparer=preparer, status_log=log)
        assert state == before and draft == draft_before and lock.locked()

    if branch == "none":
        assert result == Disabled()
        assert probe.builds == 0 and not preparer.requests and not log.records
        return
    assert probe.builds == 1
    expected_request = PrepareRequest(STEP, EstimatedTokens(estimated), TokenCount(threshold))
    context_max = initial.context_max
    assert context_max is not None
    if branch == "below":
        report = Report(
            "not_needed",
            "automatic",
            BELOW,
            EstimatedTokens(estimated),
            TokenCount(threshold),
            context_max,
            0,
        )
        assert result == report and not preparer.requests
        assert log.records == [
            StatusRecord(
                initial.session_id,
                STEP,
                "not_needed",
                EstimatedTokens(estimated),
                TokenCount(threshold),
                BELOW,
                None,
            )
        ]
    elif branch == "prepare":
        assert preparer.requests == [expected_request]
        assert result is answer and not log.records
    else:
        assert preparer.requests == [expected_request]
        assert result == Report(
            "failed",
            "automatic",
            FAILED,
            EstimatedTokens(estimated),
            TokenCount(threshold),
            context_max,
            0,
        )
        assert log.records == [
            StatusRecord(
                initial.session_id,
                STEP,
                "failed",
                EstimatedTokens(estimated),
                TokenCount(threshold),
                FAILED,
                Failure(
                    "SyntheticCompactionError",
                    f"<{SyntheticCompactionError.__module__}.SyntheticCompactionError>",
                ),
            )
        ]
        assert MARKER not in repr(log.records) and MARKER not in repr(result)
    assert not lock.locked() and label
