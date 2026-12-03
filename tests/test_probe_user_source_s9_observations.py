"""Frozen synthetic S9 projections, not a whole Source/D snapshot comparison.

Source result03 SHA575752b9c09403655a1bec7148c7e97cc01c24a505c9df16ca49044fa356473f:
prepared global393..517/enriched3176..3299, local1128..1267,
extra planning4075..4084, mixed5036..5469. S9 observations table covers ten cases.
Source was read only, never imported/executed. D keeps stable ActorId authors,
whole-input anchors/clock9 (Source0), mixed excluded absence input3 (Source4),
and an empty logical skip input5. D preserves immutable local planning tuples
where Source makes a list. Only legitimate projections are compared below.
"""

from copy import deepcopy
from pathlib import Path

import pytest
from local_capture_fakes import (
    LocalCase,
    local_state,
    observed_contents,
    observed_events,
    observed_owner,
    physical_case,
)
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.user.prepare.contracts import GlobalHistory, LocalHistory
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.director.references.history.validate import run as validating
from backend_logic.roles.director.references.history.validate.contracts import Input as HistoryInput
from backend_logic.sessions.compaction.automatic.probe.user.prepare import run as probing
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


def observed_planning(case: LocalCase) -> tuple[str, ...] | None:
    owner = observed_owner(case)
    if owner is None:
        return None
    if owner == "frontB":
        return (
            "ROTEIRO (private direction; never reveal it or script anyone's choices):",
            "  Focus: Synthetic balcony; situation: A synthetic bell waits",
            "  Participants: Synthetic Bo",
            "  Local objective: Consider the bell",
            "  Exit condition: The bell question is settled",
            "  Local resolutions: 0/6; budget exhaustion is not success.",
        )
    lines: tuple[str, ...] = (
        "ROTEIRO (private direction; never reveal it or script anyone's choices):",
        "  Focus: Synthetic alcove; situation: A synthetic letter waits",
        "  Participants: Synthetic Ada",
        "  Local objective: Consider the letter",
        "  Exit condition: The letter question is settled",
        "  Local resolutions: 0/6; budget exhaustion is not success.",
    )
    if case == "enriched-focused-A":
        lines += (
            "  Physical condition: Synthetic passage.aperture=open; mode=current;"
            " recorded attainment=False",
            "  Physical condition: Synthetic passage.security=locked; mode=attained;"
            " recorded attainment=False",
        )
    return lines


def observed_extra(case: LocalCase) -> tuple[str, ...]:
    owner = observed_owner(case)
    if owner is None:
        decisions = '{"front": null, "decisions": []}'
    elif owner == "frontA":
        decisions = (
            '{"front": "Synthetic alcove", "decisions": [{"actor_ref": "Synthetic Ada", '
            '"front": "Synthetic alcove", "question": "Open the letter?", '
            '"depends_on_events": ["The noticed letter"]}, {"actor_ref": "Synthetic Ada", '
            '"front": null, "question": "Keep the letter?", '
            '"depends_on_events": ["The noticed letter"]}]}'
        )
    else:
        decisions = (
            '{"front": "Synthetic balcony", "decisions": [{"actor_ref": "Synthetic Bo", '
            '"front": "Synthetic balcony", "question": "Ring the bell?", '
            '"depends_on_events": ["The noticed bell"]}, {"actor_ref": "Synthetic Bo", '
            '"front": null, "question": "Leave the balcony?", '
            '"depends_on_events": ["The noticed bell"]}]}'
        )
    return "PENDING DECISIONS IN THIS FRONT:", decisions


@pytest.mark.parametrize(
    ("case", "directives", "golden", "global_count", "prepared_count", "event_count"),
    (
        ("no-front", "", "base", 2, 2, 0),
        ("populated-control", "", "base", 2, 2, 2),
        ("forced-other", "", "base", 2, 2, 1),
        ("skip-first", "", "base", 1, 1, 1),
        ("enriched-no-front", "", "single", 2, 2, 0),
        ("enriched-focused-A", "", "base", 2, 2, 2),
        ("mixed-focused-B", "Synthetic private direction", "mixed", 15, 8, 5),
        ("populated-control", "", "base", 2, 2, 2),
        ("populated-control", " \t\n", "base", 2, 2, 2),
        ("populated-control", " \tSynthetic wrapped direction \n", "wrapped", 2, 2, 2),
    ),
)
async def test_actual_s9_user_preparation(
    case: LocalCase,
    directives: str,
    golden: str,
    global_count: int,
    prepared_count: int,
    event_count: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = local_state(case)
    # S8 README: shared seed has unrelated 'A quiet encounter.' directives.
    # Bind observed raw directives only in this test, BEFORE taking the baseline.
    state.narrator_directives = directives
    state.history.validate()
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    refs: list[References] = []
    validations: list[HistoryInput] = []
    real_refs, real_validate = references.run, validating.run
    async with lock:
        checked = checking.run(submission(baseline(physical_case(case))))
        prepared = await preparing.run(
            PrepareInput(state, checked),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s9-observation",
        )
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)

        def capture(candidate: ReferenceInput) -> References:
            assert lock.locked() and candidate.characters is draft.state.characters
            product = real_refs(candidate)
            refs.append(product)
            return product

        def validate(candidate: HistoryInput) -> None:
            assert lock.locked() and candidate.history is draft.state.history
            validations.append(candidate)
            real_validate(candidate)

        monkeypatch.setattr(references, "run", capture)
        monkeypatch.setattr(validating, "run", validate)
        actual = probing.run(draft)
        context, local = actual.context, actual.system.captured.local
        expected_system = (
            Path(__file__).parent / "fixtures/director_system_s8" / f"{golden}.txt"
        ).read_bytes()
        assert actual.system.system.encode("utf-8") == expected_system
        assert len(refs) == (4 if observed_owner(case) is None else 5)
        assert context.references is refs[-1] and context.references is not refs[-2]
        assert validations[-1].references is context.references
        assert sum(len(item.records) for item in validations[-1].history.inputs) == global_count
        names = (
            ("Synthetic Ada",) if case == "enriched-no-front" else ("Synthetic Ada", "Synthetic Bo")
        )
        assert (
            tuple(context.references.public(actor) for actor in context.references.present) == names
        )
        if local is None:
            assert isinstance(context.history, GlobalHistory)
            assert context.history.inputs is draft.state.history
            contents = tuple(
                record.content for item in context.history.inputs.inputs for record in item.records
            )
            assert contents == ("Synthetic prior speech", "  synthetic hello  ")
            assert all(
                record.speaker == ActorId("C1")
                for item in context.history.inputs.inputs
                for record in item.records
            )
            assert (
                context.direction_lines is actual.system.captured.planning.planning.direction_lines
            )
        else:
            assert isinstance(context.history, LocalHistory)
            contents = tuple(row.record.content for row in context.history.rows)
            assert contents == observed_contents(case)
            assert all(a is b for a, b in zip(context.history.rows, local.history, strict=True))
            assert context.event_lines is local.event_lines
            assert context.direction_lines is local.planning_lines
            assert all(row.before.narrative_tick == 9 for row in context.history.rows)
            if case == "mixed-focused-B":
                assert tuple(row.record.speaker for row in context.history.rows) == (
                    ActorId("C1"),
                    ActorId("C2"),
                    ActorId("C2"),
                    ActorId("C2"),
                    ActorId("C1"),
                    ActorId("C1"),
                    ActorId("C1"),
                    ActorId("C1"),
                )
                assert tuple(row.record.content_type for row in context.history.rows) == (
                    "speech",
                    "speech",
                    "action",
                    "thought",
                    "speech",
                    "action",
                    "speech",
                    "speech",
                )
                assert tuple(row.record.audience for row in context.history.rows) == (
                    None,
                    (),
                    (),
                    (),
                    None,
                    (ActorId("C2"),),
                    (ActorId("C2"),),
                    None,
                )
                assert tuple(row.turn_number for row in context.history.rows) == (
                    4,
                    4,
                    4,
                    4,
                    4,
                    4,
                    4,
                    5,
                )
            if case == "skip-first":
                assert draft.state.history.inputs[-1].turn_number == 5
                assert draft.state.history.inputs[-1].records == []
        assert len(contents) == prepared_count and len(context.event_lines) == event_count
        assert context.event_lines == observed_events(case)[1]
        assert context.direction_lines == observed_planning(case)
        assert context.story_summary == (
            "Synthetic public summary" if case == "mixed-focused-B" else ""
        )
        assert context.extra_context == observed_extra(case)
        assert context.extra_context is actual.system.captured.planning.planning.director_lines
        assert draft == draft_before and state == before and lock.locked()
        assert trace == ["submitted", "filter", "effective"]
    assert not lock.locked() and locks.session(state.session_id) is lock
