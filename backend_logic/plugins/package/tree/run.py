from backend_logic.plugins.package.contracts import PackageTree

from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> PackageTree:
    """Reject unsafe or undeclared entries; classify files into their injection roles."""
    # fmt: off
    return (
        Pipe.get(initial)
            .normalize_entries()
                .classify_files()
                    .check_required_files()
            .materialize()
    )
    # fmt: on
