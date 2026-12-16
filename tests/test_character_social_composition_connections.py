"""Finite leaves first; real directional compositions, identity and record consumer."""

from copy import deepcopy

import pytest
from session_state_fakes import case

from backend_logic.roles.character.context.social import run as social
from backend_logic.roles.character.context.social.contracts import Input, Stance, View
from backend_logic.roles.character.context.social.pipeline import Pipe as SocialPipe
from backend_logic.sessions.turn.input.contracts import InputTexts, ResolvedInput, Routing
from backend_logic.sessions.turn.input.records import run as recording
from backend_logic.sessions.turn.input.records.contracts import Input as RecordInput
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.disposition import Disposition
from backend_logic.world.characters.perspective import PersonView
from backend_logic.world.scene.audience.contracts import Audience
from backend_logic.world.scene.audience.pipeline import Pipe as AudiencePipe
from backend_logic.world.scene.contracts import Scene
from backend_logic.world.scene.hearing.pipeline import Pipe as HearingPipe


def finite_hearing(pipe: HearingPipe) -> HearingPipe:
    initial = pipe.container.input
    assert initial is not None
    assert initial.witness in {ActorId("C1"), ActorId("C2")}
    assert initial.subject in {ActorId("C1"), ActorId("C2")}
    pairs = (
        {(ActorId("C2"), ActorId("C1"))}
        if initial.zones == {"a": [], "b": ["a"]}
        else {(ActorId("C1"), ActorId("C2"))}
    )
    pipe.container.audible = (initial.witness, initial.subject) in pairs
    return pipe


def finite_candidates(pipe: AudiencePipe) -> AudiencePipe:
    initial = pipe.container.input
    assert initial is not None and initial.author == ActorId("C1")
    assert initial.cast == (ActorId("C1"), ActorId("C2"))
    pipe.container.others = {ActorId("C2")}
    return pipe


def finite_scope(pipe: AudiencePipe) -> AudiencePipe:
    initial, eligible = pipe.container.input, pipe.container.eligible
    assert initial is not None and eligible is not None
    assert eligible in (set(), {ActorId("C2")})
    recipients: tuple[ActorId, ...] | None = None if eligible else ()
    if initial.requested is not None:
        assert initial.requested == (ActorId("C1"), ActorId("C2"))
        recipients = initial.requested if eligible else (ActorId("C1"),)
    pipe.container.audience = Audience(
        recipients, "zone" if initial.requested is None else "whisper"
    )
    return pipe


def finite_view(pipe: SocialPipe) -> SocialPipe:
    initial = pipe.container.input
    assert initial is not None and initial.viewer_id == ActorId("C1")
    pipe.container.names = dict(initial.canonical_names)
    other = initial.people.get(ActorId("C2"))
    pipe.container.people = {
        ActorId("C2"): (
            PersonView(other.known_name, other.reference, other.source_turn)
            if other is not None
            else PersonView(None, "an unfamiliar person", 0)
        )
    }
    return pipe


def finite_stances(pipe: SocialPipe) -> SocialPipe:
    initial, others, labels = pipe.container.input, pipe.container.others, pipe.container.labels
    assert initial is not None and others is not None and labels is not None
    if others:
        assert others == [ActorId("C2")]
        assert initial.dyads[ActorId("C2")]["trust"].value == 0.65
        pipe.container.stances = (Stance(labels[ActorId("C2")], "confiante", None),)
    else:
        pipe.container.stances = ()
    return pipe


def finite_assemble(pipe: SocialPipe) -> SocialPipe:
    others, audience, labels, stances = (
        pipe.container.others,
        pipe.container.audience,
        pipe.container.labels,
        pipe.container.stances,
    )
    assert (
        others is not None and audience is not None and labels is not None and stances is not None
    )
    confidants: tuple[str, ...] | None = None
    if audience.origin == "whisper":
        assert audience.recipients is not None
        confidants = (labels[ActorId("C2")],) if ActorId("C2") in audience.recipients else ()
    pipe.container.view = View(tuple(labels[actor] for actor in others), stances, confidants)
    return pipe


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("whisper", [False, True])
@pytest.mark.parametrize("known", [False, True])
def test_social_and_record_scoping_use_opposite_hearing_directions(
    monkeypatch: pytest.MonkeyPatch, finite: bool, reverse: bool, whisper: bool, known: bool
) -> None:
    if finite:
        monkeypatch.setattr(HearingPipe, "assess", finite_hearing)
        monkeypatch.setattr(AudiencePipe, "prepare_candidates", finite_candidates)
        monkeypatch.setattr(AudiencePipe, "scope", finite_scope)
        monkeypatch.setattr(SocialPipe, "prepare_view", finite_view)
        monkeypatch.setattr(SocialPipe, "project_stances", finite_stances)
        monkeypatch.setattr(SocialPipe, "assemble_view", finite_assemble)
    viewer, other = ActorId("C1"), ActorId("C2")
    scene = Scene(
        "private canonical location",
        "private time",
        [viewer, other, "Player"],
        {"hidden": "never a character body/context"},
        {"a": [], "b": ["a"]} if reverse else {"a": ["b"], "b": []},
        {viewer: "a", other: "b"},
    )
    requested = (viewer, other) if whisper else None
    initial = Input(
        viewer,
        {viewer: "Ada", other: "Bruno"},
        {other: PersonView("the traveler", "a stranger", 1)} if known else {},
        scene,
        {other: {"trust": Disposition(0.5, 0.65, 0.25)}},
        requested,
    )
    before = deepcopy(initial)
    result = social.run(initial)
    label = "the traveler" if known else "an unfamiliar person"
    assert result.view.perceivable == (() if reverse else (label,))
    assert result.view.stances == (() if reverse else (Stance(label, "confiante", None),))
    assert result.view.confidants == (((label,) if reverse else ()) if whisper else None)
    expected: tuple[ActorId, ...] | None = (viewer, other) if reverse else (viewer,)
    if not whisper:
        expected = None if reverse else ()
    assert result.audience == Audience(expected, "whisper" if whisper else "zone")
    assert initial == before

    # Real migrated input-record composition, not a second copy of audience policy.
    state = case("social-rehearsal", 2, "private undo").state
    state.scene = scene
    state.characters[other] = deepcopy(state.characters[viewer])
    state.characters[other].mind.name = "Bruno"
    state.characters[other].body.name = "Bruno"
    for item in state.history.inputs:
        item.before.scene = deepcopy(scene)
        item.before.bodies[other] = deepcopy(state.characters[other].body)
        item.before.moods[other] = state.characters[other].mind.current_mood
    move = ResolvedInput(
        InputTexts("Hello", "Private thought", "", ""),
        Routing(None, False, requested),
        None,
        None,
        (),
    )
    records = recording.run(RecordInput(state, move))
    assert len(records) == 2
    assert records[0].speaker == viewer
    assert records[0].audience == (None if expected is None else list(expected))
    assert records[0].audience_origin == result.audience.origin
    assert records[1].content_type == "thought" and records[1].audience is None
