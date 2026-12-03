from dataclasses import dataclass, field
from typing import Literal

from backend_logic.plugins.manifest.contracts import PluginManifest

from .contracts import Input

type Stage = Literal["empty", "validated", "sorted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    ordered: tuple[PluginManifest, ...] = field(default_factory=tuple)
    stage: Stage = "empty"
