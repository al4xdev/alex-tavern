from ....contracts import FrontEvent
from .pipeline import Pipe


def run(initial: FrontEvent) -> None:
    Pipe.get(initial).validate().materialize()
