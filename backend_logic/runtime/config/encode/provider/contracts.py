from typing import NewType

from backend_logic.storage.files import JsonValue

PrivateProviderDocument = NewType("PrivateProviderDocument", dict[str, JsonValue])
