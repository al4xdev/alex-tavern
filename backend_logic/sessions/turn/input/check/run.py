from ..contracts import CheckedSubmission, Submission
from .pipeline import Pipe


def run(initial: Submission) -> CheckedSubmission:
    # fmt: off
    return (
        Pipe.get(initial)
            .verify()
                .materialize()
    )
    # fmt: on
