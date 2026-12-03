"""Real local leaves; invalid diagnostics are not admitted producer histories."""

from copy import deepcopy
from dataclasses import replace

import pytest
from local_capture_fakes import local_state

from backend_logic.roles.director.local.capture import run as capturing
from backend_logic.roles.director.local.capture.contracts import Input
from backend_logic.roles.director.local.capture.pipeline import Pipe
from backend_logic.sessions.state.history import HistoryRecord, UndoSnapshot
from backend_logic.world.characters.contracts import ActorId


def initial() -> Input:
    state = local_state("mixed-focused-B")
    return Input(
        state.revision,
        state.characters,
        state.scene,
        state.front_state,
        state.history,
        state.direction,
        "frontB",
        ("eventB", "receivedSelected"),
        state.story_summary,
    )


@pytest.mark.parametrize("front", ("missing", "suspended", "closed"))
def test_owner_errors_precede_references(front: str) -> None:
    candidate = initial()
    candidate.characters[ActorId("C1")].mind.name = "Narrator"
    if front != "missing":
        next(item for item in candidate.front_state.fronts if item.front_id == "frontB").status = (
            "suspended" if front == "suspended" else "closed"
        )
    else:
        candidate = replace(candidate, front_id="missing")
    with pytest.raises(ValueError, match="^Director context requires a known active front$"):
        capturing.run(candidate)


def test_none_returns_before_references_and_history_but_rejects_events() -> None:
    candidate = replace(initial(), front_id=None, selected_event_ids=())
    candidate.characters[ActorId("C1")].mind.name = "Narrator"
    candidate.history.inputs[0].records[0].speaker = ActorId("unknown")
    assert capturing.run(candidate) is None
    with pytest.raises(ValueError, match="^Unscoped Director context cannot receive front events$"):
        capturing.run(replace(candidate, selected_event_ids=("eventB",)))


@pytest.mark.parametrize("speaker", ("unknown", "Player", "Narrator", "C1"))
def test_all_history_references_checked_even_excluded_old_narration(speaker: str) -> None:
    candidate = initial()
    record = candidate.history.inputs[0].records[0]
    record.speaker = "Narrator" if speaker == "Narrator" else ActorId(speaker)
    record.content_type = "narration"
    record.audience = [ActorId("unknown audience")] if speaker in ("Narrator", "C1") else []
    pipe = Pipe.get(replace(candidate, selected_event_ids=("missing event",)))
    pipe.select_owner().capture_references()
    with pytest.raises(ValueError, match="^Unknown canonical actor reference$"):
        pipe.validate_history()
    assert not pipe.container.history_checked and pipe.container.actors is None
    assert not pipe.container.events_checked


@pytest.mark.parametrize("ids", (("eventB", "eventB"), ("unknown",), ("eventA",)))
def test_selected_event_rejection_after_history_before_copy(ids: tuple[str, ...]) -> None:
    pipe = Pipe.get(replace(initial(), selected_event_ids=ids))
    pipe.select_owner().capture_references().validate_history().capture_actors().select_history()
    assert pipe.container.selections and not pipe.container.history
    with pytest.raises(
        ValueError, match="^Selected Director events must be accepted events affecting the owner$"
    ):
        pipe.validate_events()
    assert not pipe.container.events_checked and pipe.container.current_snapshot is None


def test_actor_order_and_audibility_use_historical_anchor_not_current_presence() -> None:
    # Deliberately isolate local branches on unadmitted graphs: overlapping
    # ownership first, then active participants absent from the current scene.
    candidate = initial()
    next(
        item for item in candidate.front_state.fronts if item.front_id == "frontB"
    ).participants = [ActorId("C2"), ActorId("C1")]
    pipe = (
        Pipe.get(candidate).select_owner().capture_references().validate_history().capture_actors()
    )
    assert pipe.container.actors is not None
    assert tuple(actor.actor_id for actor in pipe.container.actors) == (
        ActorId("C2"),
        ActorId("C1"),
    )
    candidate = initial()
    candidate.scene.present_characters = []
    candidate.scene.positions.clear()
    actual = capturing.run(candidate)
    assert actual is not None
    assert tuple(row.record.content for row in actual.history) == (
        "Synthetic prior speech",
        "owned speech empty audience",
        "owned action",
        "owned thought",
        "external public historically heard",
        "external directed heard",
        "legacy Player heard",
    )
    assert all(row.record.speaker != "Narrator" for row in actual.history)
    assert all(row.record.content_type in ("speech", "thought", "action") for row in actual.history)


def test_selected_records_detach_whole_anchor_once_after_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate = initial()
    source = candidate.history.inputs[1]
    source.before.plugins.by_plugin["opaque.fixture"] = {"nested": ["private", {"number": 7}]}
    source.automatic_compaction_checkpoint_id = "synthetic-checkpoint"
    source.records.append(
        HistoryRecord(ActorId("C2"), "owned private", "thought", True, None, "zone")
    )
    pipe = Pipe.get(candidate)
    pipe.select_owner().capture_references().validate_history().capture_actors().select_history()
    assert pipe.container.selections[0].source is source
    assert not pipe.container.history and pipe.container.current_snapshot is None
    pipe.validate_events().capture_events()
    copies: list[UndoSnapshot] = []

    def copy_snapshot(snapshot: UndoSnapshot) -> UndoSnapshot:
        assert pipe.container.events_captured and pipe.container.planning_lines is None
        copies.append(snapshot)
        return deepcopy(snapshot)

    from backend_logic.roles.director.local.capture import pipeline

    monkeypatch.setattr(pipeline, "deepcopy", copy_snapshot)
    pipe.detach_history()
    assert copies == [source.before] and copies[0] is source.before
    actual = pipe.capture_planning().materialize()
    assert actual is not None
    baseline = deepcopy(actual)
    for row in actual.history:
        assert row.before == source.before and row.before is not source.before
        assert row.before is actual.history[0].before
        assert row.automatic_compaction_checkpoint_id == "synthetic-checkpoint"
        assert row.before.plugins is not source.before.plugins
        assert row.before.plugins.by_plugin is not source.before.plugins.by_plugin
    source.before.plugins.by_plugin.clear()
    source.before.watcher.quiet_turns += 1
    source.before.scene.physical_facts.clear()
    source.records[-1].content = "changed"
    assert actual == baseline
    # The detached snapshot is internally mutable, unlike its frozen captured rows.
    actual.history[0].before.watcher.quiet_turns += 1
    assert actual != baseline


def test_unknown_rendered_witness_fails_before_detach() -> None:
    candidate = initial()
    candidate.front_state.events[1].witness_ids = [ActorId("unknown")]
    pipe = Pipe.get(candidate)
    pipe.select_owner().capture_references().validate_history().capture_actors().select_history().validate_events()
    with pytest.raises(ValueError, match="^Unknown canonical actor reference$"):
        pipe.capture_events()
    assert not pipe.container.events_captured and pipe.container.current_snapshot is None


def test_empty_local_history_and_events_remain_valid() -> None:
    candidate = replace(initial(), selected_event_ids=())
    candidate.history.inputs.clear()
    candidate.front_state.events.clear()
    candidate.front_state.decisions.clear()
    actual = capturing.run(candidate)
    assert actual is not None and actual.history == () and actual.event_lines == ()
    assert actual.selected_event_indexes == frozenset()


def test_incomplete_stages_fail_explicitly() -> None:
    with pytest.raises(RuntimeError):
        Pipe().select_owner()
    with pytest.raises(RuntimeError):
        Pipe().validate_history()
    with pytest.raises(RuntimeError):
        Pipe().capture_actors()
    with pytest.raises(RuntimeError):
        Pipe().select_history()
    with pytest.raises(RuntimeError):
        Pipe().validate_events()
    with pytest.raises(RuntimeError):
        Pipe().capture_events()
    with pytest.raises(RuntimeError):
        Pipe().detach_history()
    with pytest.raises(RuntimeError):
        Pipe().materialize()
