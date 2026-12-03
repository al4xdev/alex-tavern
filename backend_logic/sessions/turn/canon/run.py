from .contracts import CanonLog, Input, Output
from .pipeline import Pipe


def run(initial: Input, *, log: CanonLog | None = None) -> Output:
    """Apply canon, scene updates, time skip, or mood updates without mutating inputs."""
    return Pipe.get(initial).apply(log=log).materialize()
