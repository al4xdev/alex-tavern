from collections.abc import Sequence
from dataclasses import dataclass

from backend_logic.catalog.scenarios.contracts import PhysicalEntityDefinition

from ...characters.contracts import ActorId


@dataclass(frozen=True, repr=False)
class Input:
    manifest: Sequence[PhysicalEntityDefinition]
    character_ids: frozenset[ActorId]
