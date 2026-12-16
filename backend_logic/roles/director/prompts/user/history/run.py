from .contracts import Input, UserHistory
from .pipeline import Pipe


def run(initial: Input) -> UserHistory:
    return Pipe.get(initial).copy_history().render_history().render_events().materialize()
