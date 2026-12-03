from typing import NewType

from backend_logic.storage.files import JsonValue

# Candidate serialized document, not Configuration and not proof of adapter admission.
DefaultCandidate = NewType("DefaultCandidate", dict[str, JsonValue])
