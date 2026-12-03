from dataclasses import dataclass

from backend_logic.roles.director.planning.contracts import PlanningContext
from backend_logic.world.characters.contracts import ActorId


@dataclass(frozen=True, repr=False)
class PlannedProbe:
    """Private estimator planning result, NOT a prompt, dispatch or speaker decision.

    Caller holds the session lock and owns the isolated draft. This slice neither
    builds messages nor implements assess.Probe.build. Control ownership is read
    only by the session-side selector; it never enters the role's capture input.
    """

    focus_actor: ActorId | None
    focus_front: str | None
    planning: PlanningContext
