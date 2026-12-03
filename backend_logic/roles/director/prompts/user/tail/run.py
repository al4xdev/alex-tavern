from .contracts import Input, UserPrompt
from .pipeline import Pipe


def run(initial: Input) -> UserPrompt:
    return (
        Pipe.get(initial)
        .render_direction()
        .render_hint()
        .render_plugin()
        .render_routing()
        .join()
        .materialize()
    )
