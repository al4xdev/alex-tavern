"""Actual S12 history and accepted events, before CURRENT SCENE; not whole-prompt parity.

Six goldens transcribed from actual Source segment12-result-02.json arrays
(history_prefix.lines), SHA256
 fe2488161d597ebf1c8d1246134b33822b746e944cabdcee1dbbeeddb8d16e5f.
Final empty list element is preserved by split("\\n"), not splitlines().
No Source imports, execution, helpers or runtime paths are needed by tests.
"""

from copy import deepcopy
from pathlib import Path

import pytest
from local_capture_fakes import LocalCase, local_state, observed_owner, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.user.history import run as rendering
from backend_logic.roles.director.prompts.user.history.contracts import Input, UserHistory
from backend_logic.roles.director.references.capture import run as capturing
from backend_logic.roles.director.references.capture.contracts import Input as CaptureInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.compaction.automatic.probe.user.forced.contracts import ForcedProbe
from backend_logic.sessions.compaction.automatic.probe.user.history import run as probing
from backend_logic.sessions.compaction.automatic.probe.user.prefix import run as prefixing
from backend_logic.sessions.compaction.automatic.probe.user.prefix.contracts import PrefixProbe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


@pytest.mark.parametrize(
    (
        "case",
        "directives",
        "system_golden",
        "prefix_golden",
        "history_golden",
        "line_count",
        "public_calls",
    ),
    (
        ("no-front", "", "base", "globalboth", "globalboth", 14, 2),
        ("populated-control", "", "base", "localA", "localA", 19, 2),
        ("forced-other", "", "base", "localB", "localB", 18, 2),
        ("skip-first", "", "base", "localB", "skipfirst", 17, 1),
        ("enriched-no-front", "", "single", "globalabsent", "globalabsent", 13, 2),
        ("enriched-focused-A", "", "base", "localA", "localA", 19, 2),
        ("mixed-focused-B", "Synthetic private direction", "mixed", "mixed", "mixed", 31, 10),
        ("populated-control", "", "base", "localA", "localA", 19, 2),
        ("populated-control", " \t\n", "base", "localA", "localA", 19, 2),
        (
            "populated-control",
            " \tSynthetic wrapped direction \n",
            "wrapped",
            "localA",
            "localA",
            19,
            2,
        ),
    ),
)
async def test_actual_s12_history(
    case: LocalCase,
    directives: str,
    system_golden: str,
    prefix_golden: str,
    history_golden: str,
    line_count: int,
    public_calls: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = local_state(case)
    state.narrator_directives = directives
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    order: list[str] = []
    drafts: list[InputDraft] = []
    prefixes: list[PrefixProbe] = []
    prefix_lines_before: list[tuple[str, ...]] = []
    forced_snapshots: list[ForcedProbe] = []
    inputs: list[Input] = []
    histories: list[UserHistory] = []
    captures: list[References] = []
    calls: list[tuple[References, str, str]] = []
    leaf_calls: list[tuple[References, str, str]] = []
    real_prefix, real_render = prefixing.run, rendering.run
    real_public, real_capture = References.public, capturing.run

    def capture(initial: CaptureInput) -> References:
        result = real_capture(initial)
        captures.append(result)
        return result

    def prefix(initial: InputDraft) -> PrefixProbe:
        order.append("prefix")
        drafts.append(initial)
        result = real_prefix(initial)
        prefixes.append(result)
        prefix_lines_before.append(tuple(result.prefix.lines))
        forced_snapshots.append(deepcopy(result.forced))
        return result

    def public(receiver: References, identity: str) -> str:
        result = real_public(receiver, identity)
        calls.append((receiver, identity, result))
        return result

    def render(initial: Input) -> UserHistory:
        assert lock.locked()
        order.append("history")
        inputs.append(initial)
        start = len(calls)
        result = real_render(initial)
        leaf_calls.extend(calls[start:])
        histories.append(result)
        return result

    monkeypatch.setattr(prefixing, "run", prefix)
    monkeypatch.setattr(rendering, "run", render)
    monkeypatch.setattr(capturing, "run", capture)
    monkeypatch.setattr(References, "public", public)
    async with lock:
        initial = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s12-observation",
        )
        draft = drafting.run(DraftInput(initial, None))
        draft_before = deepcopy(draft)
        anchor, move = draft.anchor, draft.move
        result = probing.run(draft)
        assert order == ["prefix", "history"]
        assert len(drafts) == len(inputs) == len(prefixes) == len(histories) == 1
        assert drafts[0] is draft and result.prefix is prefixes[0]
        assert result.history is histories[0]
        assert result.history.lines is result.prefix.prefix.lines
        prepared = result.prefix.forced.prepared
        context = prepared.context
        handed = inputs[0]
        assert handed.prefix is result.prefix.prefix
        assert handed.references is context.references
        assert handed.history is context.history
        assert handed.event_lines is context.event_lines
        assert handed.references is captures[-1] and captures[-1] is not captures[-2]
        assert len(captures) == (4 if observed_owner(case) is None else 5)
        assert len(leaf_calls) == public_calls
        assert all(receiver is handed.references for receiver, _, _ in leaf_calls)
        if case == "skip-first":
            assert [(identity, name) for _, identity, name in leaf_calls] == [
                (ActorId("C1"), "Synthetic Ada"),
            ]
        elif case == "mixed-focused-B":
            assert [(identity, name) for _, identity, name in leaf_calls] == [
                (ActorId("C1"), "Synthetic Ada"),
                (ActorId("C2"), "Synthetic Bo"),
                (ActorId("C2"), "Synthetic Bo"),
                (ActorId("C2"), "Synthetic Bo"),
                (ActorId("C1"), "Synthetic Ada"),
                (ActorId("C1"), "Synthetic Ada"),
                (ActorId("C2"), "Synthetic Bo"),
                (ActorId("C1"), "Synthetic Ada"),
                (ActorId("C2"), "Synthetic Bo"),
                (ActorId("C1"), "Synthetic Ada"),
            ]
        else:
            assert [(identity, name) for _, identity, name in leaf_calls] == [
                (ActorId("C1"), "Synthetic Ada"),
                (ActorId("C1"), "Synthetic Ada"),
            ]
        assert result.prefix.forced.forced.public_reference == (
            "Synthetic Bo" if case in {"forced-other", "mixed-focused-B"} else None
        )
        fixtures = Path(__file__).parent / "fixtures"
        assert prepared.system.system == (
            fixtures / "director_system_s8" / f"{system_golden}.txt"
        ).read_text(encoding="utf-8")
        expected_prefix = (
            (fixtures / "director_user_s11" / f"{prefix_golden}.txt")
            .read_text(encoding="utf-8")
            .split("\n")
        )
        assert list(prefix_lines_before[0]) == expected_prefix
        assert result.history.lines[: len(expected_prefix)] == expected_prefix
        expected_history = (
            (fixtures / "director_user_s12" / f"{history_golden}.txt")
            .read_text(encoding="utf-8")
            .split("\n")
        )
        assert result.history.lines == expected_history and len(expected_history) == line_count
        assert result.history.lines[-1] == "" and "CURRENT SCENE:" not in result.history.lines
        assert result.prefix.forced == forced_snapshots[0]
        assert state == before and draft == draft_before
        assert draft.anchor is anchor and draft.move is move
        assert lock.locked() and trace == ["submitted", "filter", "effective"]
    assert not lock.locked() and locks.session(state.session_id) is lock
