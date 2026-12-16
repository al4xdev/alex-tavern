from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Pure: the caller owns the lock, status logging, progress and the summarizer."""
    return Pipe.get(initial).select_window().partition().materialize()
