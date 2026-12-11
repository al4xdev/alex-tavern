from pathlib import Path

from backend_logic.plugins.catalog.contracts import BundledExperience

from .pipeline import Pipe


def run(initial: Path) -> tuple[BundledExperience, ...]:
    """Curated Experiences under `<initial>/experiences/`, by file name; never writes."""
    # fmt: off
    return (
        Pipe.get(initial)
            .list_documents()
                .decode_documents()
            .materialize()
    )
    # fmt: on
