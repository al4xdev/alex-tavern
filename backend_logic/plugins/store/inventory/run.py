from backend_logic.plugins.store.contracts import InventoryEntry

from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> tuple[InventoryEntry, ...]:
    """One entry per plugin id, cached or curated, with its state; pure, no I/O."""
    # fmt: off
    return (
        Pipe.get(initial)
            .group()
                .classify()
            .materialize()
    )
    # fmt: on
