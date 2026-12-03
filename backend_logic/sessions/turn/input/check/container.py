from dataclasses import dataclass

from ..contracts import CheckedSubmission, Submission


@dataclass(repr=False)
class Container:
    input: Submission | None = None
    output: CheckedSubmission | None = None
