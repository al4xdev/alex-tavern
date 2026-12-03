from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Resolve deterministic secret tokens or redact text with ``[indistinct]``."""
    return Pipe.get(initial).resolve().materialize()
