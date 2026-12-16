from .contracts import Input, UserPrefix
from .pipeline import Pipe


def run(initial: Input) -> UserPrefix:
    return (
        Pipe.get(initial)
        .select_characters()
        .render_present()
        .render_absent()
        .render_summary()
        .materialize()
    )
