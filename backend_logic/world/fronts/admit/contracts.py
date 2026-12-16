from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId

from ..contracts import FrontState


@dataclass(frozen=True, repr=False)
class Input:
    """Publish staged front work once, checking both frozen revision tokens.

    `current` is the canonical front state captured before the input began;
    `draft` is the admitted front state about to be published. Planner subdrafts
    may legitimately have advanced `draft.revision`; neither token is inferred,
    repaired or rebased (ref narrative_fronts.py:393-417).
    Effect: none on either argument; the output is a validated deep copy of
    `draft` whose revision is exactly `current.revision + 1`.
    Failure: ValueError for invalid/stale tokens, an invalid graph, or a
    transition that erases/rewrites accepted history.
    """

    current: FrontState
    draft: FrontState
    expected_revision: int
    expected_draft_revision: int
    character_ids: frozenset[ActorId]
    fact_references: frozenset[str]
