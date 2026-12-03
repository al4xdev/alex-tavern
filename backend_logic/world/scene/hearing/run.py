from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> bool:
    return Pipe.get(initial).assess().materialize()
