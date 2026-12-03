from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Compute mutual perception clusters, perceptible cast, and visible body cast."""
    return Pipe.get(initial).compute().materialize()
