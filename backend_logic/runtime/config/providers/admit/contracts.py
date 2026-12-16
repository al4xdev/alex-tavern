from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from ..contracts import ProviderId


@dataclass
class Input:
    name: ProviderId
    document: JsonValue
