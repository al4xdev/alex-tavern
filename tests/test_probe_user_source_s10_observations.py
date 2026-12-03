"""Actual S9 prefix plus S10 resolver, compared with frozen synthetic observations.

Source result01 SHA caf7dbaa8fe6c54707ea341e626e543e53d7f9f3f50f9b00c0059c64bcbf1c02:
eight None/no-public cases and two C2/Synthetic Bo/one-public cases. Source text
was read, never imported/executed. No claims beyond Source's line484 barrier:
no user formatting, messages, dispatch, models, estimation or compaction.
D retains stable authors, whole-input undo, clock9 rather than Source0, mixed
excluded absence input3 rather than4, logical empty Skip, and planning tuples.
These projections do not claim identical whole snapshots or Send reachability
for the separately tested standalone diagnostics.
"""

from copy import deepcopy
from dataclasses import replace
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
from test_probe_user_source_s9_observations import observed_extra, observed_planning

from backend_logic.roles.director.prompts.user.prepare.contracts import GlobalHistory, LocalHistory
from backend_logic.roles.director.references.capture import run as capturing
from backend_logic.roles.director.references.capture.contracts import Input as CaptureInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.director.references.forced import run as forcing
from backend_logic.roles.director.references.forced.contracts import ForcedReference
from backend_logic.roles.director.references.forced.contracts import Input as ForcedInput
from backend_logic.sessions.compaction.automatic.probe.user.forced import run as probing
from backend_logic.sessions.compaction.automatic.probe.user.prepare import run as preparing_user
from backend_logic.sessions.compaction.automatic.probe.user.prepare.contracts import PreparedProbe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.draft.contracts import InputDraft
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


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
async def test_actual_s10_forced_resolution(
    case: LocalCase,
    directives: str,
    golden: str,
    global_count: int,
    prepared_count: int,
    event_count: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = local_state(case)
    # Raw observed directives belong to this fixture, not the shared seed helper.
    state.narrator_directives = directives
    state.history.validate()
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    captures: list[References] = []
    prepared_inputs: list[InputDraft] = []
    prepared_products: list[PreparedProbe] = []
    prepared_snapshots: list[PreparedProbe] = []
    forced_inputs: list[ForcedInput] = []
    forced_products: list[ForcedReference] = []
    public_calls: list[tuple[References, str]] = []
    public_results: list[str] = []
    role_public_counts: list[int] = []
    order: list[str] = []
    real_capture, real_prepare = capturing.run, preparing_user.run
    real_force, real_public = forcing.run, References.public

    async with lock:
        checked = checking.run(submission(baseline(physical_case(case))))
        checked_before = deepcopy(checked)
        initial = await preparing.run(
            PrepareInput(state, checked),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s10-observation",
        )
        initial_before = deepcopy(initial)
        draft = drafting.run(DraftInput(initial, None))
        draft_before = deepcopy(draft)
        anchor, move = draft.anchor, draft.move

        def capture(candidate: CaptureInput) -> References:
            assert lock.locked() and candidate.characters is draft.state.characters
            result = real_capture(candidate)
            captures.append(result)
            return result

        def prepare(candidate: InputDraft) -> PreparedProbe:
            assert lock.locked()
            order.append("prepare")
            prepared_inputs.append(candidate)
            result = real_prepare(candidate)
            prepared_products.append(result)
            prepared_snapshots.append(deepcopy(result))
            return result

        def public(receiver: References, identity: str) -> str:
            public_calls.append((receiver, identity))
            result = real_public(receiver, identity)
            public_results.append(result)
            return result

        def force(candidate: ForcedInput) -> ForcedReference:
            assert lock.locked()
            order.append("force")
            forced_inputs.append(candidate)
            start = len(public_calls)
            result = real_force(candidate)
            role_public_counts.append(len(public_calls) - start)
            forced_products.append(result)
            return result

        # Every spy forwards to the actual implementation, including the leaf.
        monkeypatch.setattr(capturing, "run", capture)
        monkeypatch.setattr(preparing_user, "run", prepare)
        monkeypatch.setattr(forcing, "run", force)
        monkeypatch.setattr(References, "public", public)
        result = probing.run(draft)
        actual = result.prepared
        context, local = actual.context, actual.system.captured.local
        selected = case in {"forced-other", "mixed-focused-B"}
        assert result.forced.public_reference == ("Synthetic Bo" if selected else None)
        assert role_public_counts == [1 if selected else 0]
        assert result.prepared is prepared_products[0]
        assert result.forced is forced_products[0]
        assert order == ["prepare", "force"] and prepared_inputs[0] is draft
        assert len(prepared_inputs) == len(forced_inputs) == 1
        assert forced_inputs[0].identity is move.effective_force_speaker
        assert forced_inputs[0].references is context.references
        assert len(captures) == (4 if observed_owner(case) is None else 5)
        assert context.references is captures[-1] and context.references is not captures[-2]
        if selected:
            assert public_calls[-1][0] is context.references
            assert public_calls[-1][1] is move.effective_force_speaker
            assert result.forced.public_reference is public_results[-1]
        if case == "populated-control":
            assert actual.system.captured.planning.focus_actor == ActorId("C1")
            assert move.effective_force_speaker is None
        fixture = Path(__file__).parent / "fixtures/director_system_s8" / f"{golden}.txt"
        assert actual.system.system.encode("utf-8") == fixture.read_bytes()
        assert sum(len(item.records) for item in draft.state.history.inputs) == global_count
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
        assert context.extra_context == observed_extra(case)
        assert context.extra_context is actual.system.captured.planning.planning.director_lines
        assert context.story_summary == (
            "Synthetic public summary" if case == "mixed-focused-B" else ""
        )
        assert prepared_products == prepared_snapshots
        assert draft.anchor is anchor and draft.move is move
        assert draft == draft_before and state == before
        assert checked == checked_before and initial == initial_before
        assert lock.locked() and trace == ["submitted", "filter", "effective"]
    assert not lock.locked() and locks.session(state.session_id) is lock


async def test_d_upstream_unknown_request_normalizes_before_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D upstream normalization, NOT an observed Source10 case or Send reachability claim.
    state = local_state("populated-control")
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    selections: list[ForcedInput] = []
    real_force = forcing.run

    def force(candidate: ForcedInput) -> ForcedReference:
        selections.append(candidate)
        return real_force(candidate)

    monkeypatch.setattr(forcing, "run", force)
    async with lock:
        raw = replace(submission("populated-control"), force_speaker="unknown")
        prepared = await preparing.run(
            PrepareInput(state, checking.run(raw)),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-d-normalization",
        )
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)
        assert draft.move.routing.requested_force_speaker == "unknown"
        assert draft.move.effective_force_speaker is None
        result = probing.run(draft)
        assert result.prepared.system.captured.planning.focus_actor == ActorId("C1")
        assert len(selections) == 1 and selections[0].identity is None
        assert selections[0].references is result.prepared.context.references
        assert result.forced.public_reference is None
        assert state == before and draft == draft_before and lock.locked()
        assert trace == ["submitted", "filter", "effective"]
    assert not lock.locked()
