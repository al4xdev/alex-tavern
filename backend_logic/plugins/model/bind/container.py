from dataclasses import dataclass

from ..contracts import Model
from ..ownership import Binding


@dataclass(repr=False)
class Container:
    input: Binding | None = None
    scope: Binding | None = None
    model: Model | None = None
