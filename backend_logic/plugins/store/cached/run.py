from pathlib import Path

from backend_logic.plugins.store.contracts import Installation

from .pipeline import Pipe


def run(initial: Path) -> tuple[Installation, ...]:
    """Admitted cached packages under the absolute data root `initial`; never writes.

    The caller holds STORE_LOCK when the listing must agree with a following change.
    """
    # fmt: off
    return (
        Pipe.get(initial)
            .list_directories()
                .admit_packages()
            .materialize()
    )
    # fmt: on
