from .contracts import Input, Presence
from .pipeline import Pipe


def run(initial: Input) -> Presence:
    """Pure: the admitted list (a new list) or the first ValueError."""
    return Pipe.get(initial).confirm_sentinel().confirm_actors().materialize()
