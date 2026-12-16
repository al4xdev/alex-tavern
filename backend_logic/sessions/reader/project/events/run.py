from ..contracts import EventProjection
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> EventProjection:
    return Pipe.get(initial).select_observations().project_observations().materialize()
