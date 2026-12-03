from dataclasses import dataclass

from backend_logic.roles.director.references.capture.contracts import References

from ..assemble.contracts import Before, Binding
from .contracts import Input, Output


@dataclass(repr=False)
class Container:
    input: Input | None = None
    checkpoint_id: str | None = None
    binding: Binding | None = None
    before: Before | None = None
    references: References | None = None
    output: Output | None = None
