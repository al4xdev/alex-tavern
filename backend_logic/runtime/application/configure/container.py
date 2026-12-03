from dataclasses import dataclass

from ...config.update.contracts import Effects
from ...config.update.contracts import Output as Saved
from ..contracts import ConfigurationBinding, RuntimeState
from .contracts import Input, Stage


@dataclass
class Container:
    input: Input | None = None
    runtime: RuntimeState | None = None
    stage: Stage = "availability"
    saved: Saved | None = None
    effects: Effects | None = None
    binding: ConfigurationBinding | None = None
    published: bool = False
