from .contracts import ForcedReference, Input
from .pipeline import Pipe


def run(initial: Input) -> ForcedReference:
    return Pipe.get(initial).resolve().materialize()
