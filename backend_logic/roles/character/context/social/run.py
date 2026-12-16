from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    # fmt: off
    return (
        Pipe.get(initial)
            .prepare_view()
                .perceive_others()
                    .scope_reply()
                        .project_labels()
                            .project_stances()
                                .assemble_view()
                                    .materialize()
    )
    # fmt: on
