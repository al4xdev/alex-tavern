"""Actual S7 runs/children with seven local leaves faked: handoffs, not selection parity."""

from copy import deepcopy
from typing import Literal

import pytest
from local_capture_fakes import (
    LocalCase,
    local_state,
    observed_contents,
    observed_events,
    observed_owner,
    physical_case,
)
from physical_capture_fakes import baseline, observed_physical
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.local.capture import run as local
from backend_logic.roles.director.local.capture.container import Selection
from backend_logic.roles.director.local.capture.contracts import (
    CapturedActor,
    CapturedHistoryRow,
    CapturedRecord,
    Input,
    LocalContext,
)
from backend_logic.roles.director.local.capture.pipeline import Pipe
from backend_logic.roles.director.planning.direction.describe import run as describing
from backend_logic.roles.director.planning.direction.describe.contracts import (
    Input as DirectionInput,
)
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.sessions.compaction.automatic.probe.capture import run as probing
from backend_logic.sessions.compaction.automatic.probe.capture.pipeline import Pipe as ProbePipe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry

type Failure = Literal["none", "owner", "history", "events", "detach", "planning"]


@pytest.mark.parametrize(
    "case",
    (
        "no-front",
        "populated-control",
        "forced-other",
        "skip-first",
        "enriched-no-front",
        "enriched-focused-A",
        "mixed-focused-B",
    ),
)
@pytest.mark.parametrize("failure", ("none", "owner", "history", "events", "detach", "planning"))
async def test_actual_local_and_probe_runs_cross_meaningful_typed_handoffs(
    monkeypatch: pytest.MonkeyPatch,
    case: LocalCase,
    failure: Failure,
) -> None:
    state = local_state(case)
    canonical = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    input_trace: list[str] = []
    stages: list[str] = []
    ref_returns: list[References] = []
    direction_returns: list[tuple[str, ...]] = []
    local_returns: list[LocalContext | None] = []
    local_inputs: list[Input] = []
    selected_tuples: list[tuple[str, ...]] = []
    expected_ids, event_lines, indexes = observed_events(case)
    focus = observed_owner(case)
    real_local, real_refs, real_describe = local.run, references.run, describing.run
    real_select = ProbePipe.select_local_events

    def owner(pipe: Pipe) -> Pipe:
        assert pipe.container.input is not None
        stages.append("owner")
        if failure == "owner":
            raise ValueError("synthetic owner failure")
        initial = pipe.container.input
        assert initial.front_id == focus and initial.selected_event_ids == expected_ids
        pipe.container.owner = next(
            (front for front in initial.front_state.fronts if front.front_id == initial.front_id),
            None,
        )
        pipe.container.owner_selected = True
        return pipe

    def history(pipe: Pipe) -> Pipe:
        assert pipe.container.input is not None and pipe.container.references is ref_returns[-1]
        assert len(ref_returns) == 3
        stages.append("history")
        if failure == "history":
            raise ValueError("synthetic history failure")
        for item in pipe.container.input.history.inputs:
            for record in item.records:
                if record.speaker != "Narrator":
                    pipe.container.references.public(record.speaker)
                for identity in record.audience or []:
                    pipe.container.references.public(identity)
        pipe.container.history_checked = True
        return pipe

    def actors(pipe: Pipe) -> Pipe:
        assert pipe.container.input is not None and pipe.container.owner is not None
        assert pipe.container.history_checked
        stages.append("actors")
        pipe.container.participants = frozenset(pipe.container.owner.participants)
        pipe.container.actors = tuple(
            CapturedActor(
                identity,
                pipe.container.input.characters[identity].mind.personality,
                pipe.container.input.characters[identity].mind.current_mood,
            )
            for identity in pipe.container.owner.participants
        )
        return pipe

    def select_history(pipe: Pipe) -> Pipe:
        assert pipe.container.input is not None and pipe.container.actors is not None
        stages.append("select-history")
        # Fake selection uses literal observed content, not a competing visibility algorithm.
        expected = observed_contents(case)
        for item in pipe.container.input.history.inputs:
            pipe.container.record_buffer = []
            for record in item.records:
                if record.content not in expected:
                    continue
                assert record.speaker != "Narrator" and record.content_type != "narration"
                pipe.container.record_buffer.append(
                    CapturedRecord(
                        record.speaker,
                        record.content,
                        record.content_type,
                        record.input_transformed,
                        None if record.audience is None else tuple(record.audience),
                        record.audience_origin,
                    )
                )
            if pipe.container.record_buffer:
                pipe.container.selections.append(
                    Selection(item, tuple(pipe.container.record_buffer))
                )
        assert (
            tuple(
                record.content
                for selection in pipe.container.selections
                for record in selection.records
            )
            == expected
        )
        pipe.container.history_selected = True
        return pipe

    def validate_events(pipe: Pipe) -> Pipe:
        assert pipe.container.input is not None and pipe.container.history_selected
        stages.append("events")
        if failure == "events":
            raise ValueError("synthetic events failure")
        pipe.container.events = {
            event.event_id: event for event in pipe.container.input.front_state.events
        }
        pipe.container.selected_ids = set(pipe.container.input.selected_event_ids)
        assert pipe.container.selected_ids <= pipe.container.events.keys()
        assert tuple(pipe.container.input.selected_event_ids) == expected_ids
        pipe.container.events_checked = True
        return pipe

    def capture_events(pipe: Pipe) -> Pipe:
        assert pipe.container.events_checked
        stages.append("event-lines")
        pipe.container.event_lines = list(event_lines)
        pipe.container.selected_indexes = set(indexes)
        pipe.container.events_captured = True
        return pipe

    def detach(pipe: Pipe) -> Pipe:
        assert pipe.container.events_captured
        stages.append("detach")
        if failure == "detach":
            raise ValueError("synthetic detach failure")
        for selection in pipe.container.selections:
            pipe.container.current_snapshot = deepcopy(selection.source.before)
            for record in selection.records:
                pipe.container.history.append(
                    CapturedHistoryRow(
                        selection.source.turn_number,
                        pipe.container.current_snapshot,
                        selection.source.automatic_compaction_checkpoint_id,
                        record,
                    )
                )
        pipe.container.history_detached = True
        return pipe

    monkeypatch.setattr(Pipe, "select_owner", owner)
    monkeypatch.setattr(Pipe, "validate_history", history)
    monkeypatch.setattr(Pipe, "capture_actors", actors)
    monkeypatch.setattr(Pipe, "select_history", select_history)
    monkeypatch.setattr(Pipe, "validate_events", validate_events)
    monkeypatch.setattr(Pipe, "capture_events", capture_events)
    monkeypatch.setattr(Pipe, "detach_history", detach)

    async with lock:
        prepared = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline(physical_case(case))))),
            input_filter=PassThrough(locks, input_trace),
            observer=Observer(locks, input_trace),
            new_operation_id=lambda: "synthetic-local-rehearsal",
        )
        prepared_before = deepcopy(prepared)
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)

        def capture_refs(candidate: ReferenceInput) -> References:
            assert (
                candidate.characters is draft.state.characters
                and candidate.scene is draft.state.scene
            )
            assert lock.locked()
            result = real_refs(candidate)
            ref_returns.append(result)
            return result

        def describe(candidate: DirectionInput) -> tuple[str, ...]:
            assert candidate.characters is draft.state.characters
            assert candidate.front_state is draft.state.front_state
            assert candidate.direction is draft.state.direction and candidate.front_id == focus
            assert lock.locked()
            if direction_returns and failure == "planning":
                raise ValueError("synthetic planning failure")
            result = real_describe(candidate)
            direction_returns.append(result)
            return result

        def select_events(pipe: ProbePipe) -> ProbePipe:
            result = real_select(pipe)
            assert result.container.selected_event_ids is not None
            selected_tuples.append(result.container.selected_event_ids)
            return result

        def capture_local(candidate: Input) -> LocalContext | None:
            assert (
                candidate.characters is draft.state.characters
                and candidate.scene is draft.state.scene
            )
            assert (
                candidate.history is draft.state.history
                and candidate.front_state is draft.state.front_state
            )
            assert candidate.direction is draft.state.direction and candidate.front_id == focus
            assert candidate.game_revision == draft.state.revision
            assert candidate.public_story_summary == draft.state.story_summary
            assert candidate.selected_event_ids == expected_ids and lock.locked()
            assert candidate.selected_event_ids is selected_tuples[0]
            local_inputs.append(candidate)
            result = real_local(candidate)
            local_returns.append(result)
            return result

        monkeypatch.setattr(references, "run", capture_refs)
        monkeypatch.setattr(describing, "run", describe)
        monkeypatch.setattr(local, "run", capture_local)
        monkeypatch.setattr(ProbePipe, "select_local_events", select_events)
        should_fail = failure == "owner" or (focus is not None and failure != "none")
        order = ["owner", "history", "actors", "select-history", "events", "event-lines", "detach"]
        if should_fail:
            with pytest.raises(ValueError, match=f"synthetic {failure} failure"):
                probing.run(draft)
            assert stages == (order if failure == "planning" else order[: order.index(failure) + 1])
            assert not local_returns
            assert len(direction_returns) == (0 if focus is None else 1)
        else:
            actual = probing.run(draft)
            assert actual.local is local_returns[0]
            assert actual.physical == observed_physical(physical_case(case))
            if focus is None:
                assert actual.local is None and stages == ["owner"]
                assert len(ref_returns) == 2 and not direction_returns
            else:
                assert actual.local is not None and stages == order
                assert len(ref_returns) == 3 and len(direction_returns) == 2
                assert actual.local.planning_lines is direction_returns[1]
                assert direction_returns[0] == direction_returns[1]
                assert direction_returns[0] is not direction_returns[1]
                assert tuple(
                    row.record.content for row in actual.local.history
                ) == observed_contents(case)
                assert (
                    actual.local.event_lines == event_lines
                    and actual.local.selected_event_indexes == indexes
                )
                assert actual.local.public_story_summary == state.story_summary
                for row in actual.local.history:
                    source = next(
                        item
                        for item in draft.state.history.inputs
                        if item.turn_number == row.turn_number
                    )
                    assert row.before == source.before and row.before is not source.before
                    assert row.before.scene is not source.before.scene
                    assert row.before.bodies is not source.before.bodies
                    for other in actual.local.history:
                        if row.turn_number == other.turn_number:
                            assert row.before is other.before
        assert len(local_inputs) == 1
        assert state == canonical and prepared == prepared_before and draft == draft_before
        assert input_trace == ["submitted", "filter", "effective"]
        assert locks.session(state.session_id) is lock and lock.locked()
    assert locks.session(state.session_id) is lock and not lock.locked()
