from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId

from ..contracts import FrontState


@dataclass(frozen=True, repr=False)
class Input:
    """In-process candidate, not an admitted graph or wire decoder.

    Caller supplies the current cast and canonical entity.dimension references.
    Success checks Source narrative_fronts.validate_front_state constraints only:
    no world provenance, transition acceptance, revision advancement or writes.
    The candidate and supplied sets must remain unchanged, including on failure.
    PhysicalCondition dimension/state use D's closed typed vocabulary as a caller
    precondition. Like Source, graph shape checks those fields as strings only;
    this process does not establish vocabulary, dimension/state pairing or world
    consistency. Canonical physical admission is a separate owning process.
    """

    state: FrontState
    character_ids: frozenset[ActorId]
    fact_references: frozenset[str]
