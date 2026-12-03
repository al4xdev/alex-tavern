from dataclasses import dataclass, field

from ..contracts import ActiveConfiguration


@dataclass
class Container:
    input: ActiveConfiguration | None = field(default=None, repr=False)
    snapshot: ActiveConfiguration | None = field(default=None, repr=False)
