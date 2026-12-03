from dataclasses import dataclass

from backend_logic.llm.call.contracts import Recorded
from backend_logic.runtime.application.contracts import ModelBinding

from .contracts import Draw, Input
from .source.contracts import Source


@dataclass(repr=False)
class Container:
    input: Input | None = None
    binding: ModelBinding | None = None
    exists: bool | None = None
    source: Source | None = None
    # Active target equals the recorded one after check_target.
    target_checked: bool | None = None
    recorded: Recorded | None = None
    payload_sha256: str | None = None
    draws: tuple[Draw, ...] | None = None
