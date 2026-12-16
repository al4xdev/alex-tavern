from pathlib import Path

from backend_logic.plugins.package.contracts import AdmittedPackage

from .pipeline import Pipe


def run(initial: Path) -> AdmittedPackage:
    """Admit an absolute package directory or raise PackageError; reads, never writes."""
    # fmt: off
    return (
        Pipe.get(initial)
            .read_manifest()
            .list_entries()
                .validate_tree()
                    .compile_modules()
            .materialize()
    )
    # fmt: on
