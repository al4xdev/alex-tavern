from dataclasses import dataclass
from typing import Literal

from .contracts import Input, PluginManifest

type Stage = Literal["empty", "admitted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    manifest: PluginManifest | None = None
    stage: Stage = "empty"
