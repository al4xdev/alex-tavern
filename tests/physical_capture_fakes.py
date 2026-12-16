"""Synthetic S6 input slices; explicit typed construction is not full registry admission."""

from typing import Literal

from probe_planning_fakes import make_state
from test_director_capture_source_s5_observations import Case

from backend_logic.roles.director.bodies.capture.contracts import CapturedBody
from backend_logic.roles.director.physical.capture.contracts import (
    CapturedActor,
    CapturedEntity,
    CapturedPassage,
    CapturedValue,
    PassageDimension,
    PhysicalContext,
    RequiredRead,
)
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.physical.contracts import (
    ActorDimensions,
    ActorEntity,
    ApertureState,
    IntegrityState,
    ObjectDimensions,
    ObjectEntity,
    PassageDimensions,
    PassageEntity,
    PhysicalValue,
    SecurityState,
    TraversabilityState,
    VitalityState,
)
from backend_logic.world.physical.receipts import PhysicalCondition

type PhysicalCase = Case | Literal["enriched-no-front", "enriched-focused-A"]


def baseline(case: PhysicalCase) -> Case:
    if case == "enriched-no-front":
        return "no-front"
    if case == "enriched-focused-A":
        return "populated-control"
    return case


def physical_state(case: PhysicalCase) -> SessionState:
    state = make_state(baseline(case))
    if case not in ("enriched-no-front", "enriched-focused-A"):
        return state
    entities = state.durable_state.physical_entities
    for identity, key in (("C1", "Synthetic Ada actor"), ("C2", "Synthetic Bo actor")):
        entities[identity] = ActorEntity(
            identity,
            key,
            None,
            0,
            "synthetic-registration",
            ActorDimensions(
                vitality=PhysicalValue[VitalityState]("active", 0, "synthetic-registration", None)
            ),
        )
    entities["passage-id"] = PassageEntity(
        "passage-id",
        "Synthetic passage",
        "Synthetic elsewhere" if case == "enriched-focused-A" else "Synthetic room",
        0,
        "synthetic-registration",
        PassageDimensions(
            aperture=PhysicalValue[ApertureState]("closed", 0, "synthetic-registration", None),
            security=PhysicalValue[SecurityState]("unlocked", 0, "synthetic-registration", None),
            integrity=PhysicalValue[IntegrityState]("intact", 0, "synthetic-registration", None),
            traversability=PhysicalValue[TraversabilityState](
                "clear", 0, "synthetic-registration", None
            ),
        ),
    )
    entities["external-id"] = ObjectEntity(
        "external-id",
        "Synthetic external object",
        "Synthetic elsewhere",
        0,
        "synthetic-registration",
        ObjectDimensions(
            integrity=PhysicalValue[IntegrityState]("intact", 0, "synthetic-registration", None)
        ),
    )
    if case == "enriched-no-front":
        state.scene.present_characters = [ActorId("C1")]
        state.scene.positions.pop(ActorId("C2"), None)
    else:
        owner = state.front_state.fronts[1]
        assert owner.front_id == "frontA"
        owner.fact_references = ["passage-id.integrity"]
        owner.beats[0].physical_conditions = [
            PhysicalCondition("Synthetic passage", "aperture", "open", "current"),
            PhysicalCondition("Synthetic passage", "security", "locked", "attained"),
        ]
        assert not owner.beats[0].attained_conditions
    # Prior history remains the pre-enrichment synthetic snapshot, as in SourceS6.
    # Actual prepare captures the current enriched before-image for pending input5.
    state.history.validate()
    return state


def observed_bodies(case: PhysicalCase) -> tuple[CapturedBody, ...]:
    """Literal SourceS6 observations, not a projection of the candidate input."""
    ada = CapturedBody(
        ActorId("C1"), "Synthetic Ada", "synthetic blue coat", "synthetic appearance"
    )
    if case == "enriched-no-front":
        return (ada,)
    return (
        ada,
        CapturedBody(ActorId("C2"), "Synthetic Bo", "synthetic red scarf", "synthetic appearance"),
    )


def observed_physical(case: PhysicalCase) -> PhysicalContext:
    """Literal return fields from segment06-result-01.json, including 419–518/583–665."""
    owner: str | None = None
    label: str | None = None
    if case in ("populated-control", "enriched-focused-A"):
        owner, label = "frontA", "Synthetic alcove"
    elif case in ("forced-other", "skip-first"):
        owner, label = "frontB", "Synthetic balcony"
    entities: tuple[CapturedEntity, ...] = ()
    reads: tuple[RequiredRead, ...] = ()
    if case in ("enriched-no-front", "enriched-focused-A"):
        dimensions: tuple[PassageDimension, ...] = (
            ("aperture", CapturedValue[ApertureState]("closed", 0, "synthetic-registration", None)),
            (
                "security",
                CapturedValue[SecurityState]("unlocked", 0, "synthetic-registration", None),
            ),
            (
                "integrity",
                CapturedValue[IntegrityState]("intact", 0, "synthetic-registration", None),
            ),
        )
        if case == "enriched-no-front":
            dimensions += (
                (
                    "traversability",
                    CapturedValue[TraversabilityState]("clear", 0, "synthetic-registration", None),
                ),
            )
            entities = (
                CapturedActor(
                    "C1",
                    "Synthetic Ada actor",
                    None,
                    0,
                    "synthetic-registration",
                    (
                        (
                            "vitality",
                            CapturedValue[VitalityState](
                                "active", 0, "synthetic-registration", None
                            ),
                        ),
                    ),
                ),
            )
        else:
            reads = (("Synthetic passage", "aperture", "closed"),)
        entities += (
            CapturedPassage(
                "passage-id",
                "Synthetic passage",
                "Synthetic room" if case == "enriched-no-front" else "Synthetic elsewhere",
                0,
                "synthetic-registration",
                dimensions,
            ),
        )
    return PhysicalContext(
        0,
        0,
        owner,
        label,
        "Synthetic room",
        entities,
        reads,
        (("Synthetic Ada", ActorId("C1")), ("Synthetic Bo", ActorId("C2"))),
        frozenset(("lamp", "weather")),
        observed_bodies(case),
    )
