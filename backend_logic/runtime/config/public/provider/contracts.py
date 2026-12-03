from typing import NewType

from backend_logic.storage.files import JsonValue

# External JSON output with dynamic adapter-owned keys, NOT canonical provider state.
# Constructing this nominal type alone does not validate secrecy or wire structure.
PublicProviderDocument = NewType("PublicProviderDocument", dict[str, JsonValue])
