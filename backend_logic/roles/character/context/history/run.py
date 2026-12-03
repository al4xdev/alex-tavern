from .contracts import HistoryText, Input
from .pipeline import Pipe


def run(initial: Input) -> HistoryText:
    # fmt: off
    return (
        Pipe.get(initial)
            .prepare_view()
                .select_visible()
                    .project_identities()
                        .select_window()
                            .render()
                                .materialize()
    )
    # fmt: on
