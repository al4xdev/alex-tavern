from .contracts import Input, Prompt
from .pipeline import Pipe


def run(initial: Input) -> Prompt:
    # fmt: off
    return (
        Pipe.get(initial)
            .select_public()
                .render_user()
                    .render_system()
                        .materialize()
    )
    # fmt: on
