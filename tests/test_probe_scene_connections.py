"""S13 wiring rehearsal: real S12, only the unfinished scene leaf is fake."""

from copy import deepcopy
from pathlib import Path
from typing import Literal, Self

import pytest
from local_capture_fakes import LocalCase, local_state, physical_case
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.user.scene import run as rendering
from backend_logic.roles.director.prompts.user.scene.contracts import Input, UserScene
from backend_logic.roles.director.prompts.user.scene.pipeline import Pipe as RolePipe
from backend_logic.sessions.compaction.automatic.probe.user.history import run as historizing
from backend_logic.sessions.compaction.automatic.probe.user.history.contracts import HistoryProbe
from backend_logic.sessions.compaction.automatic.probe.user.scene import run as probing
from backend_logic.sessions.compaction.automatic.probe.user.scene.pipeline import Pipe as ProbePipe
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
    ("case", "directives", "system_golden", "history_golden", "failure"),
    (
        ("no-front", "", "base", "globalboth", None),
        ("populated-control", "", "base", "localA", None),
        ("forced-other", "", "base", "localB", None),
        ("skip-first", "", "base", "skipfirst", None),
        ("enriched-no-front", "", "single", "globalabsent", None),
        ("enriched-focused-A", "", "base", "localA", None),
        ("mixed-focused-B", "Synthetic private direction", "mixed", "mixed", None),
        ("populated-control", "", "base", "localA", None),
        ("populated-control", " \t\n", "base", "localA", None),
        ("populated-control", " \tSynthetic wrapped direction \n", "wrapped", "localA", None),
        ("no-front", "", "base", "globalboth", "history"),
        ("populated-control", "", "base", "localA", "scene"),
    ),
)
async def test_connected_scene_rehearsal(
    case: LocalCase,
    directives: str,
    system_golden: str,
    history_golden: str,
    failure: Literal["history", "scene"] | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    drafts: list[InputDraft] = []
    histories: list[HistoryProbe] = []
    history_lines_before: list[tuple[str, ...]] = []
    inputs: list[Input] = []
    products: list[UserScene] = []
    real_history = historizing.run

    def history(initial: InputDraft) -> HistoryProbe:
        calls.append("history")
        drafts.append(initial)
        if failure == "history":
            raise LeafError("history")
        result = real_history(initial)
        histories.append(result)
        history_lines_before.append(tuple(result.history.lines))
        return result

    class FakeScene(RolePipe):
        def render_scene(self) -> Self:
            initial = self.container.input
            assert initial is not None
            calls.append("scene")
            inputs.append(initial)
            if failure == "scene":
                raise LeafError("scene")
            self.container.present_ids = tuple(
                identity
                for identity in initial.characters
                if identity in initial.scene.present_characters
            )
            self.container.lines = initial.history.lines
            self.container.lines.append(f"rehearsed:scene={initial.scene.location}")
            self.container.stage = "scene"
            return self

        def render_physical(self) -> Self:
            initial = self.container.input
            assert initial is not None and self.container.lines is not None
            calls.append("physical")
            count = 0 if initial.physical is None else len(initial.physical.entities)
            self.container.lines.append(f"rehearsed:physical={count}")
            self.container.stage = "physical"
            return self

        def render_moods(self) -> Self:
            initial = self.container.input
            assert (
                initial is not None
                and self.container.lines is not None
                and self.container.present_ids is not None
            )
            calls.append("moods")
            scope = "global" if initial.local_actors is None else "local"
            count = (
                len(self.container.present_ids)
                if initial.local_actors is None
                else len(initial.local_actors)
            )
            self.container.lines.append(f"rehearsed:moods={scope}:{count}")
            self.container.stage = "moods"
            products.append(UserScene(self.container.lines))
            return self

    monkeypatch.setattr(historizing, "run", history)
    monkeypatch.setattr(rendering, "Pipe", FakeScene)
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
            new_operation_id=lambda: "synthetic-s13-rehearsal",
        )
        draft = drafting.run(DraftInput(initial, None))
        draft_before = deepcopy(draft)
        if failure is not None:
            with pytest.raises(LeafError, match=failure):
                probing.run(draft)
            assert not products
            assert calls == (["history"] if failure == "history" else ["history", "scene"])
        else:
            result = probing.run(draft)
            assert calls == ["history", "scene", "physical", "moods"]
            assert result.history is histories[0]
            assert result.scene.lines is histories[0].history.lines
            assert result.scene.lines is products[0].lines
            handed = inputs[0]
            prepared = histories[0].prefix.forced.prepared
            captured = prepared.system.captured
            local = captured.local
            assert handed.history is histories[0].history
            assert handed.characters is draft.state.characters
            assert handed.scene is draft.state.scene
            assert handed.references is prepared.context.references
            assert handed.physical is captured.physical
            assert handed.local_actors is (None if local is None else local.actors)
            fixtures = Path(__file__).parent / "fixtures"
            expected_history = (
                (fixtures / "director_user_s12" / f"{history_golden}.txt")
                .read_text(encoding="utf-8")
                .split("\n")
            )
            assert list(history_lines_before[0]) == expected_history
            expected_entities = len(captured.physical.entities)
            expected_scope = "global" if local is None else "local"
            expected_moods = 2 if case == "no-front" else 1
            assert result.scene.lines == [
                *expected_history,
                f"rehearsed:scene={draft.state.scene.location}",
                f"rehearsed:physical={expected_entities}",
                f"rehearsed:moods={expected_scope}:{expected_moods}",
            ]
            assert result.history.prefix.forced.forced.public_reference == (
                "Synthetic Bo" if case in {"forced-other", "mixed-focused-B"} else None
            )
            assert prepared.system.system == (
                fixtures / "director_system_s8" / f"{system_golden}.txt"
            ).read_text(encoding="utf-8")
        assert drafts == [draft] and drafts[0] is draft
        assert state == before and draft == draft_before and lock.locked()
        assert trace == ["submitted", "filter", "effective"]
    assert not lock.locked()


def test_incomplete_scene_compositions() -> None:
    pipe = ProbePipe()
    with pytest.raises(RuntimeError, match="isolated input draft"):
        pipe.prepare_history()
    with pytest.raises(RuntimeError, match="actual history probe"):
        pipe.render_scene()
    with pytest.raises(RuntimeError, match="has not completed"):
        pipe.materialize()
    role = RolePipe()
    with pytest.raises(RuntimeError, match="has not completed"):
        role.materialize()
    role.container.lines = ["partial"]
    with pytest.raises(RuntimeError, match="has not completed"):
        role.materialize()
