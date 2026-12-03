"""Actual hearing/audience/record compositions; no original runtime or fake codecs."""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from session_state_fakes import case

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.sessions.turn.input.check.run import run as check_submission
from backend_logic.sessions.turn.input.contracts import (
    EffectiveObservation,
    InputContext,
    InputTexts,
    ResolvedInput,
    Routing,
    Submission,
    SubmittedObservation,
)
from backend_logic.sessions.turn.input.records.contracts import Input as RecordsInput
from backend_logic.sessions.turn.input.records.run import run as record_input
from backend_logic.sessions.turn.input.resolve.contracts import Input as ResolveInput
from backend_logic.sessions.turn.input.resolve.run import run as resolve_input
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.scene.audience.contracts import Audience
from backend_logic.world.scene.audience.contracts import Input as AudienceInput
from backend_logic.world.scene.audience.pipeline import Pipe as AudiencePipe
from backend_logic.world.scene.audience.run import run as scope_audience
from backend_logic.world.scene.contracts import Scene
from backend_logic.world.scene.hearing.contracts import Input as HearingInput
from backend_logic.world.scene.hearing.pipeline import Pipe as HearingPipe
from backend_logic.world.scene.hearing.run import run as can_hear


def scene() -> Scene:
    return Scene(
        "Hall",
        "night",
        [*(ActorId(f"C{number}") for number in range(1, 7)), "Player"],
        {"private-code": "UNUSED-431"},
        {"subject": ["reverse"], "direct": ["subject"], "reverse": [], "far": ["direct"]},
        {
            ActorId("C1"): "subject",
            ActorId("C2"): "direct",
            ActorId("C3"): "reverse",
            ActorId("C4"): "far",
            ActorId("C5"): "subject",
            ActorId("C7"): "direct",
        },
    )


def audience_input(requested: tuple[ActorId, ...] | None = None) -> AudienceInput:
    return AudienceInput(
        scene(), tuple(ActorId(f"C{number}") for number in range(1, 8)), ActorId("C1"), requested
    )


def state() -> SessionState:
    value = case("audience-connections", 3, "private-anchor-secret").state
    value.scene = scene()
    value.characters = {
        ActorId(f"C{number}"): Character(
            Mind(f"Actor {number}", "careful", ["private knowledge"], "calm"),
            Body(f"Actor {number}", "private body", "coat"),
        )
        for number in range(1, 8)
    }
    return value


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("direct", True),
        ("reverse", False),
        ("transitive", False),
        ("same", True),
        ("missing-witness", True),
        ("missing-subject", True),
        ("no-graph", True),
        ("unknown-zone", False),
        ("same-unknown-zone", True),
    ],
)
def test_hearing_exact_directed_and_shared_space_rules(
    mode: Literal[
        "direct",
        "reverse",
        "transitive",
        "same",
        "missing-witness",
        "missing-subject",
        "no-graph",
        "unknown-zone",
        "same-unknown-zone",
    ],
    expected: bool,
) -> None:
    source = scene()
    witness, subject = ActorId("C2"), ActorId("C1")
    if mode == "reverse":
        witness, subject = subject, witness
    elif mode == "transitive":
        witness = ActorId("C4")
    elif mode == "same":
        witness = ActorId("C5")
    elif mode == "missing-witness":
        witness = ActorId("C6")
    elif mode == "missing-subject":
        subject = ActorId("unplaced-subject")
    elif mode == "no-graph":
        source.zones.clear()
        witness = ActorId("C4")
    elif mode == "unknown-zone":
        source.positions[witness] = "not-a-graph-node"
    elif mode == "same-unknown-zone":
        source.positions[witness] = "not-a-graph-node"
        source.positions[subject] = "not-a-graph-node"
    initial = HearingInput(source.zones, source.positions, witness, subject)
    before = deepcopy(initial)
    assert can_hear(initial) is expected
    assert initial == before


def test_hearing_has_no_presence_authority_and_no_cached_graph() -> None:
    source = scene()
    absent = ActorId("C7")
    assert absent not in source.present_characters
    initial = HearingInput(source.zones, source.positions, absent, ActorId("C1"))
    assert can_hear(initial) is True
    source.zones["direct"] = []
    pipe = HearingPipe.get(initial).assess()
    assert pipe.container.audible is False
    assert pipe.materialize() is False
    source.zones["direct"] = ["subject"]
    assert can_hear(initial) is True


def test_candidates_admit_present_cast_only_then_actual_hearing_scopes() -> None:
    initial = audience_input()
    # Defensive candidate selection is not proof that this malformed roster is a session.
    initial.scene.present_characters.extend([ActorId("unknown"), ActorId("C2")])
    initial = replace(initial, cast=(*initial.cast, ActorId("C2"), ActorId("Player")))
    before = deepcopy(initial)
    pipe = AudiencePipe.get(initial).prepare_candidates()
    assert pipe.container.others == {ActorId(f"C{number}") for number in range(2, 7)}
    pipe.assess_hearers()
    assert pipe.container.eligible == {ActorId("C2"), ActorId("C5"), ActorId("C6")}
    assert pipe.scope().materialize() == Audience(
        (ActorId("C2"), ActorId("C5"), ActorId("C6")), "zone"
    )
    assert initial == before


@pytest.mark.parametrize("mode", ["no-graph", "same", "unplaced", "subject-only"])
def test_public_none_requires_all_other_candidates_to_hear(
    mode: Literal["no-graph", "same", "unplaced", "subject-only"],
) -> None:
    initial = audience_input()
    if mode == "no-graph":
        initial.scene.zones.clear()
    elif mode == "same":
        initial.scene.positions = {}
        for actor in initial.cast:
            initial.scene.positions[actor] = "subject"
    elif mode == "unplaced":
        del initial.scene.positions[initial.author]
    else:
        initial.scene.present_characters = [initial.author, "Player"]
    assert scope_audience(initial) == Audience(None, "zone")


@pytest.mark.parametrize("requested", [None, (ActorId("C3"),), ()])
def test_empty_physical_or_explicit_scope_is_not_public(
    requested: tuple[ActorId, ...] | None,
) -> None:
    initial = audience_input(requested)
    initial.scene.positions = {
        actor: "subject" if actor == initial.author else "reverse" for actor in initial.cast
    }
    assert scope_audience(initial) == Audience((), "zone" if requested is None else "whisper")


@pytest.mark.parametrize("zoned", [False, True])
def test_requested_order_and_author_intersection_never_add_recipients(zoned: bool) -> None:
    requested = (ActorId("C6"), ActorId("C3"), ActorId("C2"), ActorId("C1"))
    initial = audience_input(requested)
    if not zoned:
        initial.scene.zones.clear()
    before = deepcopy(initial)
    expected = (ActorId("C1"), ActorId("C2"), ActorId("C6")) if zoned else requested
    assert scope_audience(initial) == Audience(expected, "whisper")
    assert initial == before
    # Author membership is retained when supplied, never inserted for a different recipient.
    assert scope_audience(replace(initial, requested=(initial.author,))) == Audience(
        (initial.author,), "whisper"
    )
    assert scope_audience(replace(initial, requested=(ActorId("C2"),))) == Audience(
        (ActorId("C2"),), "whisper"
    )


def test_registered_author_need_not_be_present_at_generic_scoping_boundary() -> None:
    initial = audience_input((ActorId("C1"), ActorId("C2")))
    initial.scene.present_characters.remove(initial.author)
    before = deepcopy(initial)
    assert scope_audience(initial) == Audience((ActorId("C1"), ActorId("C2")), "whisper")
    assert initial == before


@pytest.mark.parametrize("author", ["unknown", "Player", "Narrator"])
def test_author_admission_rejects_unknown_and_reserved_with_fixed_error(author: str) -> None:
    initial = audience_input()
    registered = initial.cast if author == "unknown" else (*initial.cast, ActorId(author))
    pipe = AudiencePipe.get(replace(initial, author=ActorId(author), cast=registered))
    with pytest.raises(ValueError) as error:
        pipe.prepare_candidates()
    assert str(error.value) == "Audience requires a registered nonreserved author"
    assert pipe.container.others is None
    assert pipe.container.eligible is None
    assert pipe.container.audience is None


def test_valid_midpipeline_scope_and_immutable_detached_result() -> None:
    initial = audience_input((ActorId("C2"), ActorId("C3")))
    initial.scene.present_characters = [ActorId("C1"), ActorId("C2"), ActorId("C3"), "Player"]
    pipe = AudiencePipe.get(initial)
    pipe.container.others = {ActorId("C2"), ActorId("C3")}
    pipe.container.eligible = {ActorId("C2")}
    output = pipe.scope().materialize()
    assert output == Audience((ActorId("C2"),), "whisper")
    pipe.container.eligible.clear()
    initial.scene.zones.clear()
    assert output == Audience((ActorId("C2"),), "whisper")
    assert scope_audience(initial) == Audience((ActorId("C2"), ActorId("C3")), "whisper")


def test_stage_guards_do_not_confuse_empty_or_false_with_missing() -> None:
    with pytest.raises(RuntimeError):
        HearingPipe().assess()
    with pytest.raises(RuntimeError):
        HearingPipe().materialize()
    with pytest.raises(RuntimeError):
        AudiencePipe().prepare_candidates()
    with pytest.raises(RuntimeError):
        AudiencePipe().assess_hearers()
    with pytest.raises(RuntimeError):
        AudiencePipe.get(audience_input()).prepare_candidates().scope()
    with pytest.raises(RuntimeError):
        AudiencePipe().scope()
    with pytest.raises(RuntimeError):
        AudiencePipe().materialize()
    initial = audience_input(())
    initial.scene.present_characters = [initial.author, "Player"]
    assert scope_audience(initial) == Audience((), "whisper")


@pytest.mark.parametrize("zoned", [False, True])
@pytest.mark.parametrize("private", [False, True])
def test_real_records_consume_shared_scope_without_private_state_or_aliases(
    zoned: bool,
    private: bool,
) -> None:
    canonical = state()
    if not zoned:
        canonical.scene.zones.clear()
    requested = (ActorId("C6"), ActorId("C3"), ActorId("C2")) if private else None
    move = ResolvedInput(
        InputTexts(" hello ", "private thought", " reach ", ""),
        Routing(None, False, requested),
        None,
        None,
        (),
    )
    before = deepcopy(canonical)
    expected = (
        [ActorId("C2"), ActorId("C6")]
        if private and zoned
        else list(requested)
        if requested is not None
        else [ActorId("C2"), ActorId("C5"), ActorId("C6")]
        if zoned
        else None
    )
    origin: Literal["whisper", "zone"] = "whisper" if private else "zone"
    rows = record_input(RecordsInput(canonical, move))
    assert rows == [
        HistoryRecord(ActorId("C1"), " hello ", "speech", False, expected, origin),
        HistoryRecord(ActorId("C1"), "private thought", "thought", False, None, "zone"),
        HistoryRecord(ActorId("C1"), " reach ", "action", False, expected, origin),
    ]
    assert canonical == before
    canonical.scene.physical_facts = {"irrelevant": "OTHER-932"}
    canonical.characters[ActorId("C2")].mind.knowledge = ["changed private mind"]
    canonical.history.inputs[0].before.plugins.by_plugin["fixture"] = {"secret": "changed undo"}
    assert record_input(RecordsInput(canonical, move)) == rows
    if rows[0].audience is not None:
        assert rows[0].audience is not rows[2].audience
        rows[0].audience.clear()
        assert rows[2].audience == expected
        assert record_input(RecordsInput(canonical, move))[0].audience == expected
    assert move.routing.audience == requested


class InputEffects:
    def __init__(self) -> None:
        self.events: list[str] = []

    def submitted(self, initial: SubmittedObservation) -> None:
        self.events.append("submitted")

    def effective(self, initial: EffectiveObservation) -> None:
        self.events.append("effective")

    async def filter(self, initial: InputTexts, *, context: InputContext) -> InputTexts:
        self.events.append("filter")
        return initial


@pytest.mark.asyncio
async def test_empty_tuple_helper_scope_does_not_admit_empty_public_submission() -> None:
    canonical = state()
    assert scope_audience(
        AudienceInput(canonical.scene, tuple(canonical.characters), ActorId("C1"), ())
    ) == Audience((), "whisper")
    checked = check_submission(Submission(InputTexts("hello", "", "", ""), None, False, (), None))
    effects = InputEffects()
    locks = LockRegistry()
    async with locks.session(canonical.session_id):
        with pytest.raises(ValueError, match="empty list"):
            await resolve_input(
                ResolveInput(canonical, 2, checked),
                input_filter=effects,
                observer=effects,
                new_operation_id=lambda: "not-used",
            )
    assert effects.events == []
