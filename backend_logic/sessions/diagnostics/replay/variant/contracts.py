from dataclasses import dataclass, field

from backend_logic.llm.evidence.journal.decode.contracts import RecordedRequest
from backend_logic.llm.request.contracts import PromptMessage, RequestBody
from backend_logic.runtime.config.providers.contracts import TokenCount


@dataclass(frozen=True, repr=False)
class Input:
    recorded: RecordedRequest
    append_to_system: str
    replace_old: str
    replace_new: str
    # 0 keeps the recorded budget.
    max_tokens: int


@dataclass(frozen=True, repr=False)
class Variant:
    """Edited ALREADY-ADAPTED body: no adapter re-run, so no duplicated schema/policies."""

    messages: tuple[PromptMessage, ...] = field(repr=False)
    body: RequestBody = field(repr=False)
    output_tokens: TokenCount
