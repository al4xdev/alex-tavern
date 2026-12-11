from dataclasses import dataclass

from .contracts import Input, RunCallable


@dataclass
class Container:
    input: Input | None = None
    original: RunCallable | None = None
    # Parameter (name, kind) pairs and async-ness every layer must preserve.
    shape: tuple[tuple[str, str], ...] | None = None
    is_async: bool | None = None
    composed: RunCallable | None = None
