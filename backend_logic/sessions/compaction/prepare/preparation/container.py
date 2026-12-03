from dataclasses import dataclass
from typing import Literal

from ...history.partition.contracts import Partition
from ..assemble.contracts import Draft
from ..progress.emitter import Emitter
from .contracts import Input, Output


@dataclass
class Container:
    stage: Literal[
        "empty", "skipped", "retained", "announced", "summarized", "drafted", "hooked", "assembled"
    ] = "empty"
    input: Input | None = None
    emitter: Emitter | None = None
    partition: Partition | None = None
    summary: str | None = None
    draft: Draft | None = None
    # The Source tracks one model unit; the callback and the failure event share the count.
    completed_units: int = 0
    total_units: int = 0
    output: Output | None = None
