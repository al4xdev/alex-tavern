from dataclasses import dataclass

from backend_logic.llm.request.contracts import AdapterInput, PromptMessage, RequestBody
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.storage.files import JsonValue


@dataclass
class Container:
    input: AdapterInput | None = None
    messages: tuple[PromptMessage, ...] | None = None
    text_format: dict[str, JsonValue] | None = None
    requested_tokens: TokenCount | None = None
    adapted: bool = False
    body: RequestBody | None = None
