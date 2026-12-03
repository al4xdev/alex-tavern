from dataclasses import dataclass, field

from ...target.contracts import TargetConfiguration
from ..contracts import Credentials


@dataclass
class Container:
    input: TargetConfiguration | None = field(default=None, repr=False)
    credentials: Credentials | None = field(default=None, repr=False)
