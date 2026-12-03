from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Pure over a directory listing; the caller holds the session lock until the write."""
    return Pipe.get(initial).scan().next().materialize()
