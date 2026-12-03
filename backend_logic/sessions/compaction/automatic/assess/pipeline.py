from typing import Self

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.llm.estimate.run import run as estimate_prompt
from backend_logic.runtime.config.providers.contracts import TokenCount

from .container import Container
from .contracts import Disabled, Input, Measured, Output, Probe


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_policy(self) -> Self:
        """Require bool enabled. Disabled stops without probing or inspecting unused budgets.

        Enabled requires positive nonbool context/output ints and percent1..100. These
        come from admitted config, but NewType constructors alone are not validation.
        Fixed ValueError on invalid fields; do not echo config/prompt or introduce defaults.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Automatic assessment requires input")
        if type(initial.enabled) is not bool:
            raise ValueError("Invalid automatic assessment policy")
        if not initial.enabled:
            self.container.enabled = False
            return self
        if (
            type(initial.context_max) is not int
            or initial.context_max <= 0
            or type(initial.output_tokens) is not int
            or initial.output_tokens <= 0
            or type(initial.threshold_percent) is not int
            or not 1 <= initial.threshold_percent <= 100
        ):
            raise ValueError("Invalid automatic assessment policy")
        self.container.enabled = True
        return self

    def build_probe(self, *, probe: Probe) -> Self:
        if self.container.enabled is not True:
            raise RuntimeError("Prompt probing requires enabled assessment")
        self.container.messages = tuple(probe.build())
        return self

    def estimate(self) -> Self:
        if self.container.messages is None:
            raise RuntimeError("Assessment estimate requires untrimmed probe")
        self.container.estimate = estimate_prompt(self.container.messages)
        return self

    def compare(self) -> Self:
        """Source total=prompt estimate+configured output, threshold=int(context*percent/100).

        Preserve source float conversion/truncation, including its finite arithmetic
        domain; overflow fails, not an invented threshold. Equality REACHES threshold.
        No gateway-adapted8192 reservation/schema/system overhead is added here. Output
        Measured is advisory eligibility only, never permission/receipt for compaction.
        """
        initial, estimate = self.container.input, self.container.estimate
        if initial is None or self.container.enabled is not True or estimate is None:
            raise RuntimeError("Automatic comparison requires enabled policy and estimate")
        try:
            threshold = int(initial.context_max * initial.threshold_percent / 100)
        except OverflowError, ValueError:
            raise ValueError("Automatic assessment threshold cannot be represented") from None
        total = estimate.tokens + initial.output_tokens
        self.container.output = Measured(
            estimate,
            initial.output_tokens,
            EstimatedTokens(total),
            TokenCount(threshold),
            total >= threshold,
        )
        return self

    def materialize(self) -> Output:
        if self.container.enabled is False:
            return Disabled()
        if self.container.output is None:
            raise RuntimeError("Enabled assessment requires measured comparison")
        return self.container.output
