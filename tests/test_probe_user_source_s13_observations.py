"""Actual S13 scene, physical authority, and moods, before ROTEIRO; not whole-prompt parity.

Seven goldens transcribed from actual Source segment13-result-05.json arrays
(scene_mood_prefix.lines), SHA256
e8c44844c94948e96428bcc75c28c3dcb05d5fae1cf746fb2d60a380d30fd494.
Final empty list element is preserved by split("\\n"), not splitlines().
No Source imports, execution, helpers or runtime paths are needed by tests.
"""

from copy import deepcopy
from pathlib import Path

import pytest
from local_capture_fakes import LocalCase, local_state, observed_owner, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.user.scene import run as rendering
from backend_logic.roles.director.prompts.user.scene.contracts import Input, UserScene
from backend_logic.roles.director.references.capture import run as capturing
from backend_logic.roles.director.references.capture.contracts import Input as CaptureInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.compaction.automatic.probe.user.history import run as historizing
from backend_logic.sessions.compaction.automatic.probe.user.history.contracts import HistoryProbe
from backend_logic.sessions.compaction.automatic.probe.user.prefix.contracts import PrefixProbe
from backend_logic.sessions.compaction.automatic.probe.user.scene import run as probing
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
        "scene_golden",
        "line_count",
        "public_calls",
    ),
    (
        ("no-front", "", "base", "globalboth", "globalboth", "globalboth", 27, 2),
        ("populated-control", "", "base", "localA", "localA", "localA", 31, 1),
        ("forced-other", "", "base", "localB", "localB", "localB", 30, 1),
        ("skip-first", "", "base", "localB", "skipfirst", "skipfirst", 29, 1),
        ("enriched-no-front", "", "single", "globalabsent", "globalabsent", "globalabsent", 25, 1),
        ("enriched-focused-A", "", "base", "localA", "localA", "enrichedA", 31, 1),
        (
            "mixed-focused-B",
            "Synthetic private direction",
            "mixed",
            "mixed",
            "mixed",
            "mixed",
            43,
            1,
        ),
        ("populated-control", "", "base", "localA", "localA", "localA", 31, 1),
        ("populated-control", " \t\n", "base", "localA", "localA", "localA", 31, 1),
        (
            "populated-control",
            " \tSynthetic wrapped direction \n",
            "wrapped",
            "localA",
            "localA",
            "localA",
            31,
            1,
        ),
    ),
)
async def test_actual_s13_scene(
    case: LocalCase,
    directives: str,
    system_golden: str,
    prefix_golden: str,
    history_golden: str,
    scene_golden: str,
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
    histories: list[HistoryProbe] = []
    history_lines_before: list[tuple[str, ...]] = []
    prefix_snapshots: list[PrefixProbe] = []
    inputs: list[Input] = []
    scenes: list[UserScene] = []
    captures: list[References] = []
    calls: list[tuple[References, str, str]] = []
    leaf_calls: list[tuple[References, str, str]] = []
    real_history, real_render = historizing.run, rendering.run
    real_public, real_capture = References.public, capturing.run

    def capture(initial: CaptureInput) -> References:
        result = real_capture(initial)
        captures.append(result)
        return result

    def history(initial: InputDraft) -> HistoryProbe:
        order.append("history")
        drafts.append(initial)
        result = real_history(initial)
        histories.append(result)
        history_lines_before.append(tuple(result.history.lines))
        prefix_snapshots.append(deepcopy(result.prefix))
        return result

    def public(receiver: References, identity: str) -> str:
        result = real_public(receiver, identity)
        calls.append((receiver, identity, result))
        return result

    def render(initial: Input) -> UserScene:
        assert lock.locked()
        order.append("scene")
        inputs.append(initial)
        start = len(calls)
        result = real_render(initial)
        leaf_calls.extend(calls[start:])
        scenes.append(result)
        return result

    monkeypatch.setattr(historizing, "run", history)
    monkeypatch.setattr(rendering, "run", render)
    monkeypatch.setattr(capturing, "run", capture)
    monkeypatch.setattr(References, "public", public)
    async with lock:
        initial = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s13-observation",
        )
        draft = drafting.run(DraftInput(initial, None))
        draft_before = deepcopy(draft)
        anchor, move = draft.anchor, draft.move
        result = probing.run(draft)
        assert order == ["history", "scene"]
        assert len(drafts) == len(inputs) == len(histories) == len(scenes) == 1
        assert drafts[0] is draft and result.history is histories[0]
        assert result.scene is scenes[0]
        assert result.scene.lines is result.history.history.lines
        assert result.scene.lines is result.history.prefix.prefix.lines
        prepared = result.history.prefix.forced.prepared
        captured = prepared.system.captured
        local = captured.local
        handed = inputs[0]
        assert handed.history is result.history.history
        assert handed.characters is draft.state.characters
        assert handed.scene is draft.state.scene
        assert handed.references is prepared.context.references
        assert handed.physical is captured.physical
        assert handed.local_actors is (None if local is None else local.actors)
        assert handed.references is captures[-1] and captures[-1] is not captures[-2]
        assert len(captures) == (4 if observed_owner(case) is None else 5)
        assert len(leaf_calls) == public_calls
        assert all(receiver is handed.references for receiver, _, _ in leaf_calls)
        if case == "no-front":
            assert [(identity, name) for _, identity, name in leaf_calls] == [
                (ActorId("C1"), "Synthetic Ada"),
                (ActorId("C2"), "Synthetic Bo"),
            ]
        elif case in {"forced-other", "skip-first", "mixed-focused-B"}:
            assert [(identity, name) for _, identity, name in leaf_calls] == [
                (ActorId("C2"), "Synthetic Bo"),
            ]
        else:
            assert [(identity, name) for _, identity, name in leaf_calls] == [
                (ActorId("C1"), "Synthetic Ada"),
            ]
        assert result.history.prefix.forced.forced.public_reference == (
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
        assert result.scene.lines[: len(expected_prefix)] == expected_prefix
        expected_history = (
            (fixtures / "director_user_s12" / f"{history_golden}.txt")
            .read_text(encoding="utf-8")
            .split("\n")
        )
        assert list(history_lines_before[0]) == expected_history
        assert result.scene.lines[: len(expected_history)] == expected_history
        expected_scene = (
            (fixtures / "director_user_s13" / f"{scene_golden}.txt")
            .read_text(encoding="utf-8")
            .split("\n")
        )
        assert result.scene.lines == expected_scene and len(expected_scene) == line_count
        assert result.scene.lines[-1] == ""
        joined = "\n".join(result.scene.lines)
        for later_header in (
            "ROTEIRO",
            "UPCOMING EVENT",
            "PLUGIN CONTEXT",
            "ROUTING CONSTRAINT",
        ):
            assert later_header not in joined
        assert result.history.prefix.forced == prefix_snapshots[0].forced
        assert state == before and draft == draft_before
        assert draft.anchor is anchor and draft.move is move
        assert lock.locked() and trace == ["submitted", "filter", "effective"]
    assert not lock.locked() and locks.session(state.session_id) is lock
