from dataclasses import dataclass, field
from typing import Literal, Protocol

from backend_logic.llm.estimate.contracts import EstimatedTokens, PromptEstimate
from backend_logic.llm.request.contracts import Message
from backend_logic.runtime.config.application.contracts import ThresholdPercent
from backend_logic.runtime.config.providers.contracts import TokenCount


@dataclass(frozen=True)
class Input:
    enabled: bool
    context_max: TokenCount
    output_tokens: TokenCount
    threshold_percent: ThresholdPercent


class Probe(Protocol):
    def build(self) -> tuple[Message, ...]:
        """Caller owns isolated draft with pending input applied, lock and scoped context.

        Build an UNTRIMMED Director prompt before gateway language/punctuation/provider
        schema/budget adaptation, as runner1630–1657. Never mutate canonical state, dispatch
        a model, read new config or persist. This port does NOT implement those contexts
        or bless raw ReaderState/canonical records as prompts. Disabled never calls it.
        """
        ...


@dataclass(frozen=True)
class Disabled:
    kind: Literal["disabled"] = field(default="disabled", init=False)


@dataclass(frozen=True)
class Measured:
    prompt: PromptEstimate
    reserved_output: TokenCount
    estimated_context: EstimatedTokens
    threshold: TokenCount
    reached: bool
    kind: Literal["measured"] = field(default="measured", init=False)


type Output = Disabled | Measured
