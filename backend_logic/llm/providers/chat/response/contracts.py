from dataclasses import dataclass, field
from typing import Literal

from ....transport.envelope.contracts import Output as Envelope


@dataclass(frozen=True)
class Input:
    envelope: Envelope = field(repr=False)
    cache: Literal["deepseek", "llama_cpp"]
