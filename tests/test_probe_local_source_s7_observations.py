"""Actual S7 probe capture, not builder-body or full Source/D wire parity.

Golden: segment07-result-01.json SHA256
4bea29ac515da6a4e3c92ae761d80307d7777a01ec6edf025985917570d792fd.
Source stopped CALL_KW1106/entry0 before builder body. D uses stable C1, not
Player; whole-input UndoSnapshots (clock9, not Source0), not per-record scenes.
Mixed excluded absence is input3/prefix2 rather than Source input4/prefix3.
Thought-audience/actor-narration diagnostics do not prove producer reachability.
"""

from copy import deepcopy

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

from backend_logic.roles.director.bodies.capture import run as bodies
from backend_logic.roles.director.bodies.capture.contracts import CapturedBody
from backend_logic.roles.director.bodies.capture.contracts import Input as BodyInput
from backend_logic.roles.director.local.capture import run as local
from backend_logic.roles.director.local.capture.contracts import CapturedRecord, Input, LocalContext
from backend_logic.roles.director.local.capture.pipeline import Pipe
from backend_logic.roles.director.planning.direction.describe import run as describing
from backend_logic.roles.director.planning.direction.describe.contracts import (
    Input as DirectionInput,
)
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import (
    Input as ReferenceInput,
)
from backend_logic.roles.director.references.capture.contracts import (
    References,
)
from backend_logic.sessions.compaction.automatic.probe.capture import run as probing
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.validate import run as validation
from backend_logic.world.fronts.validate.contracts import Input as GraphInput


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
async def test_actual_s7_probe_capture(case: LocalCase, monkeypatch: pytest.MonkeyPatch) -> None:
    state = local_state(case)
    state.history.validate()
    # Historical graph admission is distinct from producer reachability and
    # physical registry/provenance admission, which this test does not invent.
    for item in state.history.inputs:
        validation.run(
            GraphInput(
                item.before.front_state,
                frozenset(state.characters),
                frozenset(
                    f"{entity.entity_id}.{dimension}"
                    for entity in item.before.durable_state.physical_entities.values()
                    for dimension in entity.dimensions
                ),
            )
        )
    canonical = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    calls: list[str] = []
    refs: list[References] = []
    directions: list[tuple[str, ...]] = []
    locals_: list[LocalContext | None] = []
    body_returns: list[tuple[CapturedBody, ...]] = []
    ids, event_lines, indexes = observed_events(case)
    owner = observed_owner(case)
    real_local, real_refs, real_describe, real_bodies, real_detach = (
        local.run,
        references.run,
        describing.run,
        bodies.run,
        Pipe.detach_history,
    )
    async with lock:
        checked = checking.run(submission(baseline(physical_case(case))))
        checked_before = deepcopy(checked)
        prepared = await preparing.run(
            PrepareInput(state, checked),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s7-observation",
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
            calls.append("references")
            result = real_refs(candidate)
            refs.append(result)
            return result

        def describe(candidate: DirectionInput) -> tuple[str, ...]:
            assert candidate.characters is draft.state.characters
            assert candidate.front_state is draft.state.front_state
            assert candidate.direction is draft.state.direction and candidate.front_id == owner
            assert lock.locked()
            calls.append("describe")
            result = real_describe(candidate)
            directions.append(result)
            return result

        def capture_bodies(candidate: BodyInput) -> tuple[CapturedBody, ...]:
            assert (
                candidate.characters is draft.state.characters
                and candidate.scene is draft.state.scene
            )
            assert lock.locked()
            calls.append("bodies")
            result = real_bodies(candidate)
            body_returns.append(result)
            return result

        def detach(pipe: Pipe) -> Pipe:
            assert pipe.container.events_captured and len(directions) == 1
            calls.append("detach")
            return real_detach(pipe)

        def capture_local(candidate: Input) -> LocalContext | None:
            assert (
                candidate.characters is draft.state.characters
                and candidate.scene is draft.state.scene
            )
            assert (
                candidate.history is draft.state.history
                and candidate.front_state is draft.state.front_state
            )
            assert candidate.direction is draft.state.direction
            assert candidate.front_id == owner and candidate.selected_event_ids == ids
            assert candidate.game_revision == draft.state.revision
            assert candidate.public_story_summary == draft.state.story_summary and lock.locked()
            calls.append("local")
            result = real_local(candidate)
            locals_.append(result)
            return result

        monkeypatch.setattr(references, "run", capture_refs)
        monkeypatch.setattr(describing, "run", describe)
        monkeypatch.setattr(bodies, "run", capture_bodies)
        monkeypatch.setattr(local, "run", capture_local)
        monkeypatch.setattr(Pipe, "detach_history", detach)
        actual = probing.run(draft)
        assert actual.local is locals_[0]
        assert actual.physical == observed_physical(physical_case(case))
        assert actual.physical.bodies is body_returns[0]
        if owner is None:
            assert actual.local is None and not directions and len(refs) == 2
            assert calls == ["references", "bodies", "references", "local"]
        else:
            assert actual.local is not None
            assert calls == [
                "references",
                "describe",
                "bodies",
                "references",
                "local",
                "references",
                "detach",
                "describe",
            ]
            assert len(refs) == 3 and len(directions) == 2
            assert actual.local.planning_lines is directions[1]
            assert directions[0] == directions[1] and directions[0] is not directions[1]
            expected_plan: tuple[str, ...] = (
                "ROTEIRO (private direction; never reveal it or script anyone's choices):",
                "  Focus: Synthetic alcove; situation: A synthetic letter waits"
                if owner == "frontA"
                else "  Focus: Synthetic balcony; situation: A synthetic bell waits",
                "  Participants: Synthetic Ada"
                if owner == "frontA"
                else "  Participants: Synthetic Bo",
                "  Local objective: Consider the letter"
                if owner == "frontA"
                else "  Local objective: Consider the bell",
                "  Exit condition: The letter question is settled"
                if owner == "frontA"
                else "  Exit condition: The bell question is settled",
                "  Local resolutions: 0/6; budget exhaustion is not success.",
            )
            if case == "enriched-focused-A":
                expected_plan += (
                    "  Physical condition: Synthetic passage.aperture=open;"
                    " mode=current; recorded attainment=False",
                    "  Physical condition: Synthetic passage.security=locked;"
                    " mode=attained; recorded attainment=False",
                )
            assert actual.local.planning_lines == expected_plan
            assert (
                actual.local.event_lines == event_lines
                and actual.local.selected_event_indexes == indexes
            )
            assert actual.local.owner_front_reference == (
                "Synthetic alcove" if owner == "frontA" else "Synthetic balcony"
            )
            assert actual.local.game_revision == 0 and actual.local.front_revision == 0
            assert actual.local.public_story_summary == (
                "Synthetic public summary" if case == "mixed-focused-B" else ""
            )
            assert tuple(row.record.content for row in actual.local.history) == observed_contents(
                case
            )
            assert len(actual.local.actors) == 1
            actor = actual.local.actors[0]
            assert actor.actor_id == ActorId("C1" if owner == "frontA" else "C2")
            assert actor.personality == "synthetic personality"
            assert actor.mood == ("synthetic alert" if owner == "frontA" else "synthetic curious")
            for row in actual.local.history:
                source = next(
                    item
                    for item in draft.state.history.inputs
                    if item.turn_number == row.turn_number
                )
                assert row.before == source.before and row.before is not source.before
                original = next(
                    record for record in source.records if record.content == row.record.content
                )
                assert original.speaker != "Narrator" and original.content_type != "narration"
                assert row.record == CapturedRecord(
                    original.speaker,
                    original.content,
                    original.content_type,
                    original.input_transformed,
                    None if original.audience is None else tuple(original.audience),
                    original.audience_origin,
                )
                assert (
                    row.automatic_compaction_checkpoint_id
                    == source.automatic_compaction_checkpoint_id
                )
                assert row.before.scene is not source.before.scene
                assert row.before.bodies is not source.before.bodies
                assert row.before.moods is not source.before.moods
                assert row.before.plugins is not source.before.plugins
                assert row.before.perspectives is not source.before.perspectives
                assert row.before.dispositions is not source.before.dispositions
                assert row.before.durable_state is not source.before.durable_state
                assert row.before.front_state is not source.before.front_state
                assert row.before.presence_edits is not source.before.presence_edits
                assert row.before.watcher is not source.before.watcher
                assert row.before.narrative_tick == 9
                for other in actual.local.history:
                    if other.turn_number == row.turn_number:
                        assert other.before is row.before
                    else:
                        assert other.before is not row.before
            if case == "mixed-focused-B":
                assert sum(len(item.records) for item in draft.state.history.inputs) == 15
                assert tuple(row.turn_number for row in actual.local.history) == (
                    4,
                    4,
                    4,
                    4,
                    4,
                    4,
                    4,
                    5,
                )
                assert actual.local.history[6].record.speaker == ActorId("C1")
                assert actual.local.history[1].record.audience == ()
                assert actual.local.history[4].record.audience is None
                assert actual.local.history[5].record.audience == (ActorId("C2"),)
        assert trace == ["submitted", "filter", "effective"]
        assert (
            state == canonical
            and checked == checked_before
            and prepared == prepared_before
            and draft == draft_before
        )
        captured_before = deepcopy(actual)
        # Only the discarded draft mutates, AFTER all baseline comparisons.
        for item in draft.state.history.inputs:
            item.before.scene.physical_facts.clear()
            item.before.bodies.clear()
            item.before.moods.clear()
            item.before.plugins.by_plugin.clear()
            item.before.watcher.quiet_turns += 1
            item.before.front_state.events.clear()
            for record in item.records:
                record.content = "mutated diagnostic"
                if record.audience is not None:
                    record.audience.clear()
        draft.state.characters[ActorId("C1")].mind.personality = "mutated diagnostic"
        draft.state.scene.present_characters.clear()
        assert actual == captured_before
        assert state == canonical and checked == checked_before and prepared == prepared_before
        assert locks.session(state.session_id) is lock and lock.locked()
    assert locks.session(state.session_id) is lock and not lock.locked()
