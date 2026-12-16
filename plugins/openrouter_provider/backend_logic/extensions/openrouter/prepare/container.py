from dataclasses import dataclass

from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    PromptMessage,
    RequestBody,
)
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.storage.files import JsonValue


@dataclass
class Container:
    input: AdapterInput | None = None
    messages: tuple[PromptMessage, ...] | None = None
    response_format: dict[str, JsonValue] | None = None
    output_tokens: TokenCount | None = None
    adapted: bool = False
    destination: AbsoluteEndpoint | None = None
    body: RequestBody | None = None
