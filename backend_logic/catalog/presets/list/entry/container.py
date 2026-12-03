from dataclasses import dataclass
from typing import Literal

from ...contracts import PresetName, RecordRead
from ..contracts import Candidate
from .contracts import Output


@dataclass
class Container:
    input: Candidate | None = None
    name: PresetName | None = None
    source_identity_confirmed: Literal[True] | None = None
    record: RecordRead | None = None
    output: Output | None = None
