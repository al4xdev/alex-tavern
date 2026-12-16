"""Shared by replay/source (recorded hash) and replay itself (variant hash)."""

import hashlib
import json

from backend_logic.storage.files import JsonValue


def payload_hash(payload: JsonValue) -> str:
    """Stable semantic hash (source replay.payload_hash), not HTTP serialization bytes."""
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
