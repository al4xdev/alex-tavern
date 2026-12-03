from dataclasses import dataclass

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    speakers: str | None = None
    prompt: str | None = None
    directives: str | None = None
    complete: bool = False
