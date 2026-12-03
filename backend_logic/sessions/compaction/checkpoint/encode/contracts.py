from dataclasses import dataclass, field


@dataclass(frozen=True)
class EncodedCheckpoint:
    data: bytes = field(repr=False)
