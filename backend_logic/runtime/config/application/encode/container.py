from dataclasses import dataclass

from ..contracts import ApplicationSettings
from .contracts import Output


@dataclass
class Container:
    input: ApplicationSettings | None = None
    fields: Output | None = None
