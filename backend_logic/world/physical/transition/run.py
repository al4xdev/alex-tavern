from ..contracts import DurableState
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> DurableState:
    """Apply physical registrations and transitions atomically without partial mutation."""
    return Pipe.get(initial).apply_batch().admit().materialize()
