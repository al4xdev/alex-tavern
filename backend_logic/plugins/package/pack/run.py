from backend_logic.plugins.package.contracts import AdmittedPackage, PackedPackage

from .pipeline import Pipe


def run(initial: AdmittedPackage) -> PackedPackage:
    """Same admitted tree, same bytes, same digest: the source-directory package key."""
    # fmt: off
    return (
        Pipe.get(initial)
            .write_archive()
                .digest()
            .materialize()
    )
    # fmt: on
