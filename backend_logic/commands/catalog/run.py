from .contracts import Catalog
from .pipeline import Pipe


def run() -> Catalog:
    """Collect the registry seam (wrapped by plugins) and admit what it returned."""
    # fmt: off
    return (
        Pipe.get()
            .collect()
                .admit()
        .materialize()
    )
    # fmt: on
