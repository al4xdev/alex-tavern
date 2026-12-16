from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> str:
    # fmt: off
    return (
        Pipe.get(initial)
            .join_names()
                .open_prompt()
                    .append_directives()
                        .append_closing_rules()
                            .materialize()
    )
    # fmt: on
