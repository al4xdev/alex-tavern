from ..contracts import DurableState
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> DurableState:
    """Build and admit turn-zero physical state from a scenario manifest."""
    return Pipe.get(initial).parse_entities().register_and_admit().materialize()
