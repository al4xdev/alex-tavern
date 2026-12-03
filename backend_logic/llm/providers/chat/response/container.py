from dataclasses import dataclass

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.storage.files import JsonValue

from ....response.extract.contracts import ProviderContent, UsageDocument
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    document: dict[str, JsonValue] | None = None
    content: ProviderContent | None = None
    usage: UsageDocument | None = None
    usage_read: bool = False
    cache_hit: TokenCount | None = None
    cache_miss: TokenCount | None = None
    metrics_read: bool = False
