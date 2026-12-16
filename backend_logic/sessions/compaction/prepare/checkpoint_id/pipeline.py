import re
from typing import Self

from .container import Container
from .contracts import Input, Output

# ASCII digits only. The Source parses with int() and so also counted "c+7", "c1_0" and
# "c-5" (segment16 case 18); nothing ever writes such names, and the storage identity rule
# rejects them, so D refuses to let a stray file move the counter.
_NAME = re.compile(r"compaction\.c([0-9]+)\.json\Z")


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def scan(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Checkpoint scan requires input")
        found = (_NAME.fullmatch(name) for name in self.container.input.file_names)
        self.container.indices = tuple(int(match.group(1)) for match in found if match)
        return self

    def next(self) -> Self:
        if self.container.indices is None:
            raise RuntimeError("Next checkpoint requires a scan")
        # Highest index plus one, never a gap fill: ids stay increasing after deletions.
        self.container.output = f"c{max(self.container.indices, default=0) + 1:06d}"
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("Checkpoint id has not been chosen")
        return self.container.output
