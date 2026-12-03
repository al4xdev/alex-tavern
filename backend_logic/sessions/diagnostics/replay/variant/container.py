from dataclasses import dataclass

from backend_logic.llm.request.contracts import PromptMessage, RequestBody
from backend_logic.runtime.config.providers.contracts import TokenCount

from .contracts import Input, Variant


@dataclass(repr=False)
class Container:
    input: Input | None = None
    messages: tuple[PromptMessage, ...] | None = None
    body: RequestBody | None = None
    output_tokens: TokenCount | None = None
    variant: Variant | None = None
