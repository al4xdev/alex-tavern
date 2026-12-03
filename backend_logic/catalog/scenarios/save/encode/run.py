"""The omit-none choice is local to the existing authored-scenario save contract."""

from ...contracts import ScenarioDefinition
from .contracts import Output
from .pipeline import Pipe


def run(initial: ScenarioDefinition) -> Output:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .encode_authored_fields(omit_none=True)
                    .materialize()
    )
    # fmt: on
