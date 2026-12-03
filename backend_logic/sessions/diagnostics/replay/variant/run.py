from .contracts import Input, Variant
from .pipeline import Pipe


def run(initial: Input) -> Variant:
    # fmt: off
    return (
        Pipe.get(initial)
            .edit_instruction()
                .project_messages()
                    .override_budget()
                        .materialize()
    )
    # fmt: on
