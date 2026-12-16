from typing import Self

from ...prepare.contracts import Report
from ..assess import run as assessing
from ..assess.contracts import Disabled, Measured, Probe
from ..assess.contracts import Input as AssessInput
from .container import Container
from .contracts import (
    Failure,
    Input,
    Output,
    Preparer,
    PrepareRequest,
    StatusLog,
    StatusRecord,
)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_policy(self) -> Self:
        """Disabled or a non-integer budget returns before any probe work (runner 1601-1605)."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Gate policy requires empty stage and input")
        if not initial.enabled or initial.context_max is None:
            self.container.output = Disabled()
            self.container.stage = "decided"
        else:
            self.container.stage = "policy"
        return self

    def assess(self, *, probe: Probe) -> Self:
        initial = self.container.input
        if self.container.stage != "policy" or initial is None or initial.context_max is None:
            raise RuntimeError("Gate assessment requires an enabled policy")
        assessed = assessing.run(
            AssessInput(
                True, initial.context_max, initial.output_tokens, initial.threshold_percent
            ),
            probe=probe,
        )
        if not isinstance(assessed, Measured):
            raise RuntimeError("Enabled assessment must be measured")
        self.container.assessed = assessed
        self.container.stage = "assessed"
        return self

    def below_threshold(self) -> bool:
        assessed = self.container.assessed
        if self.container.stage != "assessed" or not isinstance(assessed, Measured):
            raise RuntimeError("Threshold decision requires a measured assessment")
        return not assessed.reached

    def report_not_needed(self, *, status_log: StatusLog) -> Self:
        initial, assessed = self.container.input, self.container.assessed
        if (
            self.container.stage != "assessed"
            or initial is None
            or initial.context_max is None
            or not isinstance(assessed, Measured)
            or assessed.reached
        ):
            raise RuntimeError("Not-needed report requires an assessment below the threshold")
        reason = "Estimated context remains below the threshold."
        status_log.record(
            StatusRecord(
                initial.session_id,
                initial.turn_number,
                "not_needed",
                assessed.estimated_context,
                assessed.threshold,
                reason,
                None,
            )
        )
        self.container.output = Report(
            "not_needed",
            "automatic",
            reason,
            assessed.estimated_context,
            assessed.threshold,
            initial.context_max,
            initial.undo_depth,
        )
        self.container.stage = "decided"
        return self

    async def prepare(self, *, preparer: Preparer, status_log: StatusLog) -> Self:
        initial, assessed = self.container.input, self.container.assessed
        if (
            self.container.stage != "assessed"
            or initial is None
            or initial.context_max is None
            or not isinstance(assessed, Measured)
            or not assessed.reached
        ):
            raise RuntimeError("Preparation requires an assessment that reached the threshold")
        try:
            self.container.output = await preparer.prepare(
                PrepareRequest(initial.turn_number, assessed.estimated_context, assessed.threshold)
            )
        except Exception as error:
            # The message is deliberately dropped: a summarizer failure can carry the
            # private world summary it was building, and this record is read back by tools.
            reason = "Automatic compaction failed before commit."
            status_log.record(
                StatusRecord(
                    initial.session_id,
                    initial.turn_number,
                    "failed",
                    assessed.estimated_context,
                    assessed.threshold,
                    reason,
                    Failure(
                        type(error).__name__,
                        f"<{type(error).__module__}.{type(error).__qualname__}>",
                    ),
                )
            )
            self.container.output = Report(
                "failed",
                "automatic",
                reason,
                assessed.estimated_context,
                assessed.threshold,
                initial.context_max,
                initial.undo_depth,
            )
        self.container.stage = "decided"
        return self

    def materialize(self) -> Output:
        if self.container.stage != "decided" or self.container.output is None:
            raise RuntimeError("Automatic compaction gate has not decided")
        return self.container.output
