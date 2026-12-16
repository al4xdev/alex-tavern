from dataclasses import dataclass, field

from ..contracts import Input, Record, SanitizedRecord


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    record: Record | None = field(default=None, repr=False)
    sanitized: SanitizedRecord | None = field(default=None, repr=False)
