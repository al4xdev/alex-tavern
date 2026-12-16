from ..history import InputHistory
from .contracts import HistoryImage
from .pipeline import Pipe


def run(initial: InputHistory) -> HistoryImage:
    # fmt: off
    return (
        Pipe.get(initial)
            .confirm_timeline()
                .encode_current_timeline()
                    .materialize()
    )
    # fmt: on
