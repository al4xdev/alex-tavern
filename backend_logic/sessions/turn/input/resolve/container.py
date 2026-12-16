from dataclasses import dataclass

from ..contracts import InputTexts, ResolvedInput, Routing
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    response_confirmed: bool = False
    routing: Routing | None = None
    submitted_observed: bool = False
    transformed: InputTexts | None = None
    output: ResolvedInput | None = None
    effective_observed: bool = False
