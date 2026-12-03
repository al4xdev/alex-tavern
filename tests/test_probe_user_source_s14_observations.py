"""Actual S14 tail (ROTEIRO, UPCOMING EVENT, PLUGIN CONTEXT, ROUTING) and complete messages.

Seven goldens transcribed from actual Source segment14-result-03.json arrays
(cases[].complete_messages.lines), SHA256
f0567ae77f93fba7df5536225767575d74ae711475d2694b7de0fbad2b21320c. The Source messages
equal (S8 system text, joined user text); the system side is compared with the S8 goldens.
The final empty list element is preserved by split("\\n"), not splitlines().
The automatic probe never carries an upcoming event: that branch is a destination-only
diagnostic in test_director_user_tail.py. No Source imports or execution are needed.
"""

from copy import deepcopy
from pathlib import Path

import pytest
from local_capture_fakes import LocalCase, local_state, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.llm.request.contracts import Message
from backend_logic.roles.director.prompts.user.tail import run as rendering
from backend_logic.roles.director.prompts.user.tail.contracts import Input, UserPrompt
from backend_logic.sessions.compaction.automatic.assess.contracts import Probe
from backend_logic.sessions.compaction.automatic.probe.messages import run as messaging
from backend_logic.sessions.compaction.automatic.probe.messages.port import DraftProbe
from backend_logic.sessions.compaction.automatic.probe.user.scene import run as sceneing
from backend_logic.sessions.compaction.automatic.probe.user.scene.contracts import SceneProbe
from backend_logic.sessions.compaction.automatic.probe.user.tail import run as probing
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry

CASES = (
    ("no-front", "", "base", "globalboth", 4, False),
    ("populated-control", "", "base", "localA", 11, False),
    ("forced-other", "", "base", "localB", 15, True),
    ("skip-first", "", "base", "skipfirst", 11, False),
    ("enriched-no-front", "", "single", "globalabsent", 4, False),
    ("enriched-focused-A", "", "base", "enrichedA", 13, False),
    ("mixed-focused-B", "Synthetic private direction", "mixed", "mixed", 15, True),
    ("populated-control", "", "base", "localA", 11, False),
    ("populated-control", " \t\n", "base", "localA", 11, False),
    ("populated-control", " \tSynthetic wrapped direction \n", "wrapped", "localA", 11, False),
)


def lines_of(golden: str) -> list[str]:
    path = Path(__file__).parent / "fixtures" / "director_user_s14" / f"{golden}.txt"
    return path.read_text(encoding="utf-8").split("\n")


@pytest.mark.parametrize(
    ("case", "directives", "system_golden", "golden", "tail_length", "routed"), CASES
)
async def test_actual_s14_tail_and_messages(
    case: LocalCase,
    directives: str,
    system_golden: str,
    golden: str,
    tail_length: int,
    routed: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = local_state(case)
    state.narrator_directives = directives
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    order: list[str] = []
    scenes: list[SceneProbe] = []
    handed: list[Input] = []
    prompts: list[UserPrompt] = []
    real_scene, real_tail = sceneing.run, rendering.run

    def scene(initial: InputDraft) -> SceneProbe:
        order.append("scene")
        result = real_scene(initial)
        scenes.append(result)
        return result

    def tail(initial: Input) -> UserPrompt:
        assert lock.locked()
        order.append("tail")
        handed.append(initial)
        result = real_tail(initial)
        prompts.append(result)
        return result

    monkeypatch.setattr(sceneing, "run", scene)
    monkeypatch.setattr(rendering, "run", tail)
    async with lock:
        initial = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s14-observation",
        )
        draft = drafting.run(DraftInput(initial, None))
        draft_before = deepcopy(draft)
        result = messaging.run(draft)
        assert order == ["scene", "tail"]
        assert len(scenes) == len(handed) == len(prompts) == 1
        probe_tail = result.tail
        assert probe_tail.scene is scenes[0] and probe_tail.prompt is prompts[0]
        prepared = probe_tail.scene.history.prefix.forced.prepared
        forced = probe_tail.scene.history.prefix.forced.forced
        assert handed[0].scene is scenes[0].scene
        assert handed[0].direction_lines is prepared.context.direction_lines
        assert handed[0].narrator_hint == ""
        assert handed[0].extra_context is prepared.context.extra_context
        assert handed[0].forced is forced
        assert (forced.public_reference is not None) == routed
        # The tail extends the very list earlier segments built, then joins it.
        assert probe_tail.scene.scene.lines is probe_tail.scene.history.history.lines
        expected = lines_of(golden)
        assert probe_tail.scene.scene.lines == expected
        assert probe_tail.prompt.text == "\n".join(expected)
        assert expected[-1] == "" and "UPCOMING EVENT" not in probe_tail.prompt.text
        assert len(expected) - len(lines_of_scene_prefix(golden)) == tail_length
        fixtures = Path(__file__).parent / "fixtures" / "director_system_s8"
        system = (fixtures / f"{system_golden}.txt").read_text(encoding="utf-8")
        assert prepared.system.system == system
        assert result.messages == (Message("system", system), Message("user", "\n".join(expected)))
        assert state == before and draft == draft_before
        assert lock.locked() and trace == ["submitted", "filter", "effective"]
        probe: Probe = DraftProbe(draft)
        assert probe.build() == result.messages
        assert probing.run(draft).prompt == probe_tail.prompt
    assert not lock.locked() and locks.session(state.session_id) is lock


def lines_of_scene_prefix(golden: str) -> list[str]:
    path = Path(__file__).parent / "fixtures" / "director_user_s13" / f"{golden}.txt"
    return path.read_text(encoding="utf-8").split("\n")
