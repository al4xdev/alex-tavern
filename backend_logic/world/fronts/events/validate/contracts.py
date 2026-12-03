from dataclasses import dataclass

from ...contracts import FrontEvent


@dataclass(frozen=True, repr=False)
class Input:
    # In-process candidate, not JSON. Validation proves shape/receipt legality only:
    # not witness authority, graph links, canonical provenance or content truth.
    event: FrontEvent
