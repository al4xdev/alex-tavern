from dataclasses import dataclass
from typing import NewType

from ...contracts import SanitizedRecord

# Exactly one UTF-8 JSON object followed by a single "\n"; no other newline bytes.
EncodedLine = NewType("EncodedLine", bytes)


@dataclass(frozen=True, repr=False)
class Input:
    record: SanitizedRecord
    # Wall-clock append time from the binding composition (ISO-8601 UTC).
    recorded_at: str
