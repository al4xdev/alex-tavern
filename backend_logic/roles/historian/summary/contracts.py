from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.roles.historian.prompt.contracts import Input as PromptInput
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.contracts import SessionId

AGENT = "summarizer:world"

# Source `on_model_completed(agent)`; it fires once, after the response was accepted.
type Completed = Callable[[str], None]


class ModelCall(Protocol):
    async def __call__(self, request: ModelInput) -> CallOutput:
        """Caller-bound runtime model service (provider binding, client lease, sleep)."""
        ...


@dataclass(frozen=True, repr=False)
class Input:
    """One Historian unit: the caller holds the session lock and owns the budget.

    Source `summarize` (summarizer.py 112..152). `output_tokens` is the caller's resolved
    `summarizer_max_tokens`; this role has no default of its own. A failed call raises the
    model owner's error unchanged: there is no fallback to the previous summary.
    """

    prompt: PromptInput
    session_id: SessionId
    turn_number: int
    output_tokens: TokenCount


class SummaryError(ValueError):
    """The accepted response did not carry a string `story_summary`."""

    def __init__(self) -> None:
        super().__init__("Historian response lacks a string story_summary")
