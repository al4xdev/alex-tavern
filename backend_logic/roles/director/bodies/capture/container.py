from dataclasses import dataclass

from backend_logic.roles.director.references.capture.contracts import References

from .contracts import CapturedBody, Input


@dataclass
class Container:
    input: Input | None = None
    references: References | None = None
    bodies: tuple[CapturedBody, ...] | None = None
