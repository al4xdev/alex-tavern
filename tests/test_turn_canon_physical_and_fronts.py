"""Canon, physical/body admission, time skip, and front/decision staging tests (S28b 1..6)."""

from copy import deepcopy
from pathlib import Path

import pytest
from test_compaction_restore import Harness
from test_director_beat import _make_state

from backend_logic.roles.director.beat.contracts import (
    BodyUpdateProposal,
    ConsultedRef,
    DecisionRequestProposal,
    DecisionResponseProposal,
    DirectorBeatProposal,
    PhysicalProposal,
    PhysicalRead,
    PhysicalRegistrationProposal,
    PhysicalTransitionProposal,
)
from backend_logic.roles.director.physical.capture.contracts import Input as PhysicalCaptureInput
from backend_logic.roles.director.physical.capture.run import run as capturing_physical
from backend_logic.roles.director.planning.decisions.capture.contracts import (
    Input as DecisionCaptureInput,
)
from backend_logic.roles.director.planning.decisions.capture.run import run as capturing_decisions
from backend_logic.sessions.turn.canon.contracts import (
    ApplyCanon,
    ApplyTimeSkip,
    CanonLogEvent,
    SiblingZonesLinkedEvent,
    TimeSkipEvent,
    UpdateMoods,
    UpdateScene,
    ZoneLinkDroppedEvent,
)
from backend_logic.sessions.turn.canon.run import run as applying_canon
from backend_logic.sessions.turn.physical_admit.contracts import (
    Input as PhysicalAdmitInput,
)
from backend_logic.sessions.turn.physical_admit.contracts import (
    StalePhysicalSnapshotError,
)
from backend_logic.sessions.turn.physical_admit.run import run as admitting_physical
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import (
    FrontBeat,
    FrontEvent,
    FrontState,
    NarrativeFront,
)
from backend_logic.world.fronts.resolution.contracts import (
    AcknowledgeDraft,
    AdmitFrontEvents,
    AttestDecisionResponses,
    PhysicalAttainment,
    PrepareDecisionResponses,
    RoundCandidate,
    RoundSelection,
    StageDecisionRequests,
    StageFrontResolution,
)
from backend_logic.world.fronts.resolution.run import run as resolving_fronts
from backend_logic.world.perception.scope.contracts import ScopedEvent, SourceIndex
from backend_logic.world.physical.contracts import DurableState, PassageEntity, PhysicalValue
from backend_logic.world.physical.receipts import PhysicalCondition
from backend_logic.world.scene.contracts import Scene

DISTINCT_FACT_KEYS: tuple[str, ...] = (
    "amber_lantern",
    "birch_counter",
    "copper_kettle",
    "drifted_ash",
    "ebony_bench",
    "flaxen_curtain",
    "granite_step",
    "hollow_barrel",
    "ivory_candle",
    "jasper_goblet",
    "kelp_garland",
    "linen_napkin",
    "marble_hearth",
    "nickel_latch",
    "ochre_plaster",
    "pewter_flagon",
    "quartz_pendant",
    "russet_shutter",
    "saffron_spice",
    "tallow_drips",
    "umber_wainscot",
    "velvet_cushion",
    "walnut_trestle",
    "xenon_prism",
    "yew_rafters",
    "zinc_gutter",
    "acorn_carving",
    "basalt_mortar",
    "cedar_shingles",
    "damask_runner",
    "elm_banister",
    "fennel_bundle",
    "gilded_mirror",
    "hemlock_smoke",
    "indigo_bottle",
    "juniper_bough",
    "kaolin_pitcher",
    "lapis_inlay",
    "mahogany_shelf",
    "nutmeg_grater",
    "onyx_inkwell",
)


def _s28b_state(run: Harness) -> tuple[DurableState, FrontState]:
    durable = DurableState(
        {
            "tavern-door": PassageEntity(
                "tavern-door",
                "tavern.door",
                "Tavern",
                0,
                "scenario-bootstrap:tavern-door",
                {"aperture": PhysicalValue("closed", 0, "scenario-bootstrap:tavern-door", None)},
            )
        }
    )
    return durable, FrontState(0, [], [], [], None)


def _base_proposal(
    *,
    events: list[ScopedEvent],
    physical: PhysicalProposal | None = None,
    dec_reqs: list[DecisionRequestProposal] | None = None,
    dec_resps: list[DecisionResponseProposal] | None = None,
) -> DirectorBeatProposal:
    return DirectorBeatProposal(
        next_speakers=[ActorId("C1")],
        perception_events=events,
        scene_update=None,
        mood_updates=None,
        physical_proposal=physical or PhysicalProposal(0, 0, None, [], [], [], [], []),
        zone_moves={},
        zone_link_updates={},
        decision_requests=dec_reqs or [],
        decision_responses=dec_resps or [],
        time_skip_ticks=0,
        time_skip_summary="",
        manifested_event_index=None,
        blocking={},
        extensions={},
    )


def test_apply_canon_zones_links_and_location_clamp(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    del state.characters[ActorId("C3")]
    state.scene = Scene(
        "Tavern", "evening", [ActorId("C1"), ActorId("C2"), "Player"], {"lighting": "dim"}, {}, {}
    )
    logs: list[CanonLogEvent] = []

    class Log:
        def record(self, event: CanonLogEvent) -> None:
            logs.append(event)

    # 1a: partial move clamps location, splits stage, drops unknown zone link
    out1a = applying_canon(
        ApplyCanon(
            state,
            {"location": "Courtyard", "lighting": "torches"},
            {ActorId("C1"): "hall, alcove"},
            {"hall, alcove": ["ghost-zone"]},
            2,
        ),
        log=Log(),
    )
    assert out1a.state.scene.location == "Tavern"
    assert out1a.state.scene.physical_facts["lighting"] == "torches"
    assert "hall, alcove" in out1a.state.scene.zones["Tavern"]
    assert "Tavern" in out1a.state.scene.zones["hall, alcove"]
    assert out1a.state.scene.positions == {
        ActorId("C1"): "hall, alcove",
        ActorId("C2"): "Tavern",
    }
    assert any(isinstance(e, ZoneLinkDroppedEvent) and e.dropped == ("ghost-zone",) for e in logs)

    # 1b: sibling prefix linking
    logs.clear()
    out1b = applying_canon(
        ApplyCanon(out1a.state, None, {ActorId("C2"): "hall, side"}, {}, 2),
        log=Log(),
    )
    assert "hall, side" in out1b.state.scene.zones["hall, alcove"]
    assert "hall, alcove" in out1b.state.scene.zones["hall, side"]
    assert any(isinstance(e, SiblingZonesLinkedEvent) and e.prefix == "hall" for e in logs)

    # 1c: explicit seal
    out1c = applying_canon(
        ApplyCanon(out1b.state, None, {}, {"hall, side": []}, 2),
        log=Log(),
    )
    assert out1c.state.scene.zones["hall, side"] == []

    # 1d: full-cast move updates location and clears old facts
    out1d = applying_canon(
        ApplyCanon(
            out1c.state,
            {"location": "Courtyard", "lantern": "lit"},
            {ActorId("C1"): "yard", ActorId("C2"): "yard"},
            {},
            2,
        ),
        log=Log(),
    )
    assert out1d.state.scene.location == "Courtyard"
    assert out1d.state.scene.physical_facts == {"lantern": "lit"}


def test_admit_physical_proposal_registration_transition_and_bodies(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    del state.characters[ActorId("C3")]
    state.scene = Scene(
        "Tavern", "evening", [ActorId("C1"), ActorId("C2"), "Player"], {"lighting": "dim"}, {}, {}
    )
    durable, fronts = _s28b_state(run)
    state.durable_state = durable
    state.front_state = fronts
    snapshot = deepcopy(state)

    context = capturing_physical(
        PhysicalCaptureInput(
            state.revision,
            state.characters,
            state.scene,
            state.front_state,
            state.durable_state,
            None,
        )
    )
    proposal = _base_proposal(
        events=[
            ScopedEvent(
                SourceIndex(0),
                "scene_change",
                "Narrator",
                "A clay mug rests on the counter.",
                (ActorId("C1"), ActorId("C2")),
                2,
            ),
            ScopedEvent(
                SourceIndex(1),
                "physical_outcome",
                ActorId("C1"),
                "Ana opens the tavern door and wears her silk cloak.",
                (ActorId("C2"),),
                1,
            ),
        ],
        physical=PhysicalProposal(
            base_revision=0,
            base_front_revision=0,
            owner_front=None,
            consulted_refs=[ConsultedRef("tavern.door", "aperture")],
            reads=[PhysicalRead("tavern.door", "aperture", "closed")],
            registrations=[
                PhysicalRegistrationProposal(
                    "tavern.mug", "object", "Tavern", None, {"integrity": "intact"}, 0
                )
            ],
            transitions=[
                PhysicalTransitionProposal("tavern.door", "aperture", "closed", "open", 1)
            ],
            body_updates=[
                BodyUpdateProposal(ActorId("C1"), "outfit", "wool cloak", "silk cloak", 1)
            ],
        ),
    )

    counter = 0

    def next_id() -> str:
        nonlocal counter
        counter += 1
        return f"id-{counter:04d}"

    adm = admitting_physical(PhysicalAdmitInput(state, proposal, context, 2), new_id=next_id)
    assert state == snapshot
    by_key = {e.key: e for e in adm.durable_state.physical_entities.values()}
    door = by_key["tavern.door"]
    mug = by_key["tavern.mug"]
    assert isinstance(door, PassageEntity)
    assert door.dimensions["aperture"].state == "open"
    assert door.dimensions["aperture"].updated_turn_number == 2
    assert mug.registered_turn_number == 2
    assert sorted(adm.receipts_by_event) == [0, 1]
    assert adm.receipts_by_event[0][0].change_kind == "registration"
    assert adm.receipts_by_event[1][0].change_kind == "transition"
    assert adm.bodies[ActorId("C1")].outfit == "silk cloak"

    # 2b: stale revision -> StalePhysicalSnapshotError
    stale = deepcopy(state)
    stale.revision += 1
    with pytest.raises(StalePhysicalSnapshotError):
        admitting_physical(PhysicalAdmitInput(stale, proposal, context, 2), new_id=next_id)

    # 2c: registration key shadows physical_facts -> ValueError
    shadow_prop = _base_proposal(
        events=[
            ScopedEvent(SourceIndex(0), "scene_change", "Narrator", "Light.", (ActorId("C1"),), 1)
        ],
        physical=PhysicalProposal(
            0,
            0,
            None,
            [],
            [],
            [
                PhysicalRegistrationProposal(
                    "lighting", "object", "Tavern", None, {"integrity": "intact"}, 0
                )
            ],
            [],
            [],
        ),
    )
    with pytest.raises(ValueError, match="authority"):
        admitting_physical(PhysicalAdmitInput(state, shadow_prop, context, 2), new_id=next_id)


def test_apply_time_skip_and_front_events_and_resolution(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    del state.characters[ActorId("C3")]
    state.scene = Scene(
        "Tavern", "evening", [ActorId("C1"), ActorId("C2"), "Player"], {"lighting": "dim"}, {}, {}
    )
    durable, _ = _s28b_state(run)
    state.durable_state = durable
    state.narrative_tick = 0
    logs: list[CanonLogEvent] = []

    class Log:
        def record(self, event: CanonLogEvent) -> None:
            logs.append(event)

    # Case 3: time_skip 3 -> +3, 12 -> clamp 8, 0 -> no-op
    ts3 = applying_canon(ApplyTimeSkip(state, 3, "Hours pass quietly.", 2, 0), log=Log())
    assert ts3.state.narrative_tick == 3
    assert ts3.appended_event is not None
    assert ts3.appended_event.subject == "Narrator"
    assert ts3.appended_event.witnesses == (ActorId("C1"), ActorId("C2"))
    assert isinstance(logs[-1], TimeSkipEvent) and logs[-1].ticks == 3

    ts12 = applying_canon(ApplyTimeSkip(ts3.state, 12, "Night deepens.", 2, 1), log=Log())
    assert ts12.state.narrative_tick == 11
    assert isinstance(logs[-1], TimeSkipEvent) and logs[-1].ticks == 8

    ts0 = applying_canon(ApplyTimeSkip(ts12.state, 0, "Ignored.", 2, 0), log=Log())
    assert ts0.state.narrative_tick == 11 and ts0.appended_event is None

    # Case 4: admitted front events & stage_front_resolution with PhysicalAttainment
    goal = PhysicalCondition("tavern.door", "aperture", "open", "attained")
    state.front_state = FrontState(
        revision=0,
        fronts=[
            NarrativeFront(
                "front-1",
                "Tavern Door",
                "Opening the door",
                [ActorId("C1")],
                "active",
                ["tavern-door.aperture"],
                [
                    FrontBeat(
                        "beat-1", "Open door", "Door open", "active", [], 0, 3, [goal], [], "", []
                    )
                ],
            ),
            NarrativeFront(
                "front-2", "Side Watch", "Waiting", [ActorId("C2")], "suspended", [], []
            ),
        ],
        events=[
            FrontEvent(
                "ev-existing",
                None,
                [],
                "observation",
                [],
                "Quiet tavern.",
                "Acontecimento 1 do turno 2",
                [ActorId("C1")],
                [],
                2,
            )
        ],
        decisions=[],
        scheduler_cursor=None,
    )
    ctx4 = capturing_physical(
        PhysicalCaptureInput(
            state.revision,
            state.characters,
            state.scene,
            state.front_state,
            state.durable_state,
            "front-1",
        )
    )
    prop4 = _base_proposal(
        events=[
            ScopedEvent(
                SourceIndex(0), "scene_change", "Narrator", "Mug placed.", (ActorId("C2"),), 1
            ),
            ScopedEvent(
                SourceIndex(1),
                "physical_outcome",
                ActorId("C1"),
                "Door opened.",
                (ActorId("C1"),),
                1,
            ),
        ],
        physical=PhysicalProposal(
            0,
            0,
            "Tavern Door",
            [ConsultedRef("tavern.door", "aperture")],
            [PhysicalRead("tavern.door", "aperture", "closed")],
            [
                PhysicalRegistrationProposal(
                    "tavern.mug", "object", "Tavern", "Tavern Door", {"integrity": "intact"}, 0
                )
            ],
            [PhysicalTransitionProposal("tavern.door", "aperture", "closed", "open", 1)],
            [],
        ),
    )
    counter = 0

    def next_id() -> str:
        nonlocal counter
        counter += 1
        return f"ev-{counter}"

    adm4 = admitting_physical(PhysicalAdmitInput(state, prop4, ctx4, 2), new_id=next_id)
    state.durable_state = adm4.durable_state

    ev_front = resolving_fronts(
        AdmitFrontEvents(state.front_state, prop4, "front-1", 2, adm4.receipts_by_event),
        new_id=next_id,
    ).events
    assert ev_front is not None and len(ev_front) == 2
    assert ev_front[0].public_reference == "Acontecimento 2 do turno 2"
    assert ev_front[1].public_reference == "Acontecimento 3 do turno 2"
    assert ev_front[0].affected_front_ids == ["front-1", "front-2"]
    assert ev_front[0].delivered_front_ids == ["front-1"]

    ev_global = resolving_fronts(
        AdmitFrontEvents(state.front_state, prop4, None, 2, adm4.receipts_by_event),
        new_id=next_id,
    ).events
    assert ev_global is not None and ev_global[0].delivered_front_ids == []

    staged = resolving_fronts(
        StageFrontResolution(
            state.front_state,
            state.durable_state,
            frozenset(state.characters),
            "front-1",
            ev_front,
            2,
            attainments=(PhysicalAttainment(goal, ev_front[1].event_id),),
        ),
        new_id=next_id,
    ).front_state
    assert staged is not None
    assert [e.public_reference for e in staged.events] == [
        "Acontecimento 1 do turno 2",
        "Acontecimento 2 do turno 2",
        "Acontecimento 3 do turno 2",
    ]
    beat = staged.fronts[0].beats[0]
    assert beat.resolutions_elapsed == 1
    assert beat.attained_conditions == [goal]
    assert ev_front[1].event_id in beat.evidence_event_ids


def test_decisions_staging_attestation_and_fact_eviction(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    del state.characters[ActorId("C3")]
    state.scene = Scene(
        "Tavern",
        "evening",
        [ActorId("C1"), ActorId("C2"), "Player"],
        {"crack_in_ceiling": "thin"},
        {},
        {},
    )
    durable, _ = _s28b_state(run)
    state.durable_state = durable

    ev_0 = FrontEvent(
        "ev-0",
        None,
        [],
        "observation",
        [],
        "Ana glances.",
        "Acontecimento 1 do turno 2",
        [ActorId("C1"), ActorId("C2")],
        [],
        2,
    )
    state.front_state.events.append(ev_0)
    ctx = capturing_decisions(
        DecisionCaptureInput(
            state.revision,
            state.characters,
            state.scene,
            state.front_state,
            state.durable_state,
            None,
        )
    )
    req_prop = _base_proposal(
        events=[
            ScopedEvent(
                SourceIndex(0),
                "observation",
                ActorId("C1"),
                "Ana glances.",
                (ActorId("C1"), ActorId("C2")),
                2,
            )
        ],
        dec_reqs=[DecisionRequestProposal(ActorId("C1"), "Inspect hearth?", [0])],
    )
    fs_req = resolving_fronts(
        StageDecisionRequests(
            state.revision,
            state.front_state,
            state.durable_state,
            frozenset(state.characters),
            frozenset(state.characters),
            req_prop,
            ctx,
            [ev_0],
            2,
        ),
        new_id=lambda: "dec-new",
    ).front_state
    assert fs_req is not None and len(fs_req.decisions) == 2
    assert fs_req.decisions[1].status == "pending" and fs_req.decisions[1].depends_on == ["ev-0"]

    # Case 5b/5c/5e: prepare + attest decision responses
    ev_speech = FrontEvent(
        "ev-speech",
        None,
        [],
        "audible_speech",
        [],
        "Bruno responds.",
        "Acontecimento 2 do turno 2",
        [ActorId("C1")],
        [],
        2,
    )
    state.front_state.events.append(ev_speech)
    resp_prop = _base_proposal(
        events=[
            ScopedEvent(
                SourceIndex(0),
                "audible_speech",
                ActorId("C2"),
                "Bruno responds.",
                (ActorId("C1"),),
                1,
            )
        ],
        dec_resps=[DecisionResponseProposal(ActorId("C2"), "Does Bruno open the tavern door?", 0)],
    )
    prepared = resolving_fronts(
        PrepareDecisionResponses(
            state.revision,
            state.front_state,
            state.durable_state,
            frozenset(state.characters),
            resp_prop,
            ctx,
            [ev_speech],
            2,
        ),
        new_id=lambda: "unused",
    ).prepared
    assert prepared is not None

    attested_ok = resolving_fronts(
        AttestDecisionResponses(
            state.revision, state.front_state, prepared, frozenset({ActorId("C2")})
        ),
        new_id=lambda: "unused",
    ).front_state
    assert attested_ok is not None and attested_ok.decisions[0].status == "answered"
    assert attested_ok.decisions[0].resolution_event_id == "ev-speech"

    # Without C2 in generated_actor_ids -> fails closed with ValueError (S28b Case 5 finding)
    with pytest.raises(ValueError, match="Decision answer lacks"):
        resolving_fronts(
            AttestDecisionResponses(state.revision, state.front_state, prepared, frozenset()),
            new_id=lambda: "unused",
        )

    # With responding_to + responding_actor_id -> waives generated_actor_ids
    prep_linked = resolving_fronts(
        PrepareDecisionResponses(
            state.revision,
            state.front_state,
            state.durable_state,
            frozenset(state.characters),
            resp_prop,
            ctx,
            [ev_speech],
            2,
            responding_to="dec-1",
            responding_actor_id=ActorId("C2"),
        ),
        new_id=lambda: "unused",
    ).prepared
    assert prep_linked is not None
    attested_linked = resolving_fronts(
        AttestDecisionResponses(state.revision, state.front_state, prep_linked, frozenset()),
        new_id=lambda: "unused",
    ).front_state
    assert attested_linked is not None and attested_linked.decisions[0].status == "answered"

    # Ack draft marks delivered_front_ids on active candidate
    state.front_state.fronts = [
        NarrativeFront("front-1", "Main", "Sit", [ActorId("C1")], "active", [], [])
    ]
    state.front_state.events[0].affected_front_ids = ["front-1"]
    acked = resolving_fronts(
        AcknowledgeDraft(
            state.front_state,
            RoundSelection(
                0, (RoundCandidate("front-1", 0, (ActorId("C1"),), (), ("ev-0",)),), None
            ),
            frozenset({"front-1"}),
            frozenset(state.characters),
            frozenset({"tavern-door.aperture"}),
        ),
        new_id=lambda: "unused",
    ).front_state
    assert acked is not None and acked.events[0].delivered_front_ids == ["front-1"]

    # Case 6: LRU fact eviction at cap 40 + synonym skip + mood updates
    batch_initial: dict[str, str | None] = {
        key: f"v_{idx}" for idx, key in enumerate(DISTINCT_FACT_KEYS[:39])
    }
    s1 = applying_canon(UpdateScene(state, batch_initial)).state
    assert len(s1.scene.physical_facts) == 40
    s2 = applying_canon(UpdateScene(s1, {"crack_in_ceiling": "wide"})).state
    assert list(s2.scene.physical_facts)[-1] == "crack_in_ceiling"
    s3 = applying_canon(
        UpdateScene(
            s2,
            {
                "ceiling_crack": "synonym_ignored",
                DISTINCT_FACT_KEYS[39]: "v_39",
                DISTINCT_FACT_KEYS[40]: "v_40",
            },
        )
    ).state
    assert len(s3.scene.physical_facts) == 40
    assert "ceiling_crack" not in s3.scene.physical_facts
    assert DISTINCT_FACT_KEYS[0] not in s3.scene.physical_facts
    assert DISTINCT_FACT_KEYS[1] not in s3.scene.physical_facts
    assert DISTINCT_FACT_KEYS[2] in s3.scene.physical_facts

    s4 = applying_canon(
        UpdateMoods(s3, {ActorId("C1"): "relieved", ActorId("C9"): "ignored"})
    ).state
    assert s4.characters[ActorId("C1")].mind.current_mood == "relieved"
    assert s4.characters[ActorId("C2")].mind.current_mood == "alert"
