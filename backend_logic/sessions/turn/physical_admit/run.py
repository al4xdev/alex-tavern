from collections.abc import Callable

from .contracts import Input, PhysicalAdmission
from .pipeline import Pipe


def run(initial: Input, *, new_id: Callable[[], str]) -> PhysicalAdmission:
    """Source `admit_physical_proposal` (director_physical.py 299..452)."""
    # fmt: off
    return (
        Pipe.get(initial)
            .verify_reads_and_snapshot()
                .admit_bodies()
                    .apply_batch(new_id=new_id)
                        .materialize()
    )
    # fmt: on
