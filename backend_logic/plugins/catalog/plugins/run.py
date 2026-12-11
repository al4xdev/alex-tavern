from pathlib import Path

from backend_logic.plugins.catalog.contracts import Release

from .pipeline import Pipe


def run(initial: Path) -> tuple[Release, ...]:
    """Releases of the bundled catalog at the absolute root `initial`, by directory name."""
    # fmt: off
    return (
        Pipe.get(initial)
            .list_sources()
                .pack_sources()
            .materialize()
    )
    # fmt: on
