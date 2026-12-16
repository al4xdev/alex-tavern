from .contracts import Input, PreparedContext
from .pipeline import Pipe


def run(initial: Input) -> PreparedContext:
    pipe = Pipe.get(initial).capture_references().validate_history()
    if initial.local is None:
        return pipe.prepare_global().materialize()
    return pipe.validate_owner().capture_window().prepare_local().materialize()
