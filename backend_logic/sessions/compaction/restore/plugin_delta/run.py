from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Pure. Divergence: conflicts use strict JSON-type equality (the Source `!=` treated
    1, 1.0 and True as equal, so a type-only change by a plugin was silently reverted)."""
    return Pipe.get(initial).invert().materialize()
