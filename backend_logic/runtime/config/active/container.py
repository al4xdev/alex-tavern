from dataclasses import dataclass, field

from ..contracts import Configuration
from .contracts import ActiveConfiguration


@dataclass
class Container:
    input: Configuration | None = field(default=None, repr=False)
    selection: ActiveConfiguration | None = field(default=None, repr=False)
    snapshot: ActiveConfiguration | None = field(default=None, repr=False)
