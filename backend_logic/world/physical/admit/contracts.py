from dataclasses import dataclass

from ...characters.contracts import ActorId
from ..contracts import DurableState


@dataclass(frozen=True, repr=False)
class Input:
    """A decoded registry and the canonical cast it must agree with.

    Kinds, dimensions per kind and state vocabularies are already closed by the types and
    the wire decoder; this checks what types cannot: nonblank identities, scene binding,
    provenance turns/ids, unique keys and uniform actor coverage. Nothing is mutated.
    """

    world: DurableState
    character_ids: frozenset[ActorId]
