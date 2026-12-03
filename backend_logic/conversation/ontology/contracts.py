from dataclasses import dataclass


@dataclass(frozen=True, repr=False)
class Input:
    text: str
