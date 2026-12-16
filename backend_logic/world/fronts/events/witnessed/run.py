from ...contracts import FrontEvent
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> list[FrontEvent]:
    return Pipe.get(initial).order_occurrences().select_and_validate().materialize()
