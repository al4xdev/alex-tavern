from collections.abc import Callable

from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input, *, new_id: Callable[[], str]) -> Output:
    """Admit beat front events, stage resolutions, stage/attest decisions, or acknowledge rounds."""
    return Pipe.get(initial).resolve(new_id=new_id).materialize()
