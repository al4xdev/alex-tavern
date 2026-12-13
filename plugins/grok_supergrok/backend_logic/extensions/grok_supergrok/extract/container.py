from dataclasses import dataclass

from backend_logic.llm.response.extract.contracts import ProviderContent, UsageDocument
from backend_logic.llm.transport.envelope.contracts import Output as Envelope
from backend_logic.storage.files import JsonValue


@dataclass
class Container:
    input: Envelope | None = None
    document: dict[str, JsonValue] | None = None
    content: ProviderContent | None = None
    usage: UsageDocument | None = None
    usage_read: bool = False
