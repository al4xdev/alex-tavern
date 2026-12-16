from pathlib import Path

from .contracts import Output
from .pipeline import Pipe


def run(initial: Path) -> Output:
    """Read every activation pointer under the absolute data root `initial`; never writes."""
    # fmt: off
    return (
        Pipe.get(initial)
            .list_files()
                .decode_pointers()
                    .fingerprint()
            .materialize()
    )
    # fmt: on
