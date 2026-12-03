from typing import NewType

from backend_logic.storage.files import JsonValue

# Actual persistence boundary; contains raw credentials. Do not log/cache/present it.
PrivateConfigDocument = NewType("PrivateConfigDocument", dict[str, JsonValue])
