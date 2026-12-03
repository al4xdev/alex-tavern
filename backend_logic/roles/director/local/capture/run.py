from .contracts import Input, LocalContext
from .pipeline import Pipe


def run(initial: Input) -> LocalContext | None:
    pipe = Pipe.get(initial).select_owner()
    if initial.front_id is None:
        return pipe.materialize()
    # fmt: off
    return (
        pipe.capture_references()
                .validate_history()
                    .capture_actors()
                        .select_history()
                            .validate_events()
                                .capture_events()
                                    .detach_history()
                                        .capture_planning()
                                            .materialize()
    )
    # fmt: on
