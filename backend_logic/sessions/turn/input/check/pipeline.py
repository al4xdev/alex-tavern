from typing import Self

from ..contracts import CheckedSubmission, Submission
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Submission) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def verify(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Submission checks require input")
        texts = self.container.input.texts
        if self.container.input.skip:
            if texts.speech.strip() or texts.thought.strip() or texts.action.strip():
                raise ValueError("skip cannot be combined with speech, thought, or action")
        elif not any(
            value.strip()
            for value in (
                texts.speech,
                texts.thought,
                texts.action,
                texts.event,
            )
        ):
            raise ValueError("A turn needs speech, thought, action, event, or skip")
        self.container.output = CheckedSubmission(self.container.input)
        return self

    def materialize(self) -> CheckedSubmission:
        if self.container.output is None:
            raise RuntimeError("Submission checks have not completed")
        return self.container.output
