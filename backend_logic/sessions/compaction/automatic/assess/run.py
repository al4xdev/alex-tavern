from .contracts import Input, Output, Probe
from .pipeline import Pipe


def run(initial: Input, *, probe: Probe) -> Output:
    pipe = Pipe.get(initial).select_policy()
    if pipe.container.enabled:
        # fmt: off
        return (
            pipe.build_probe(probe=probe)
                .estimate()
                    .compare()
                        .materialize()
        )
        # fmt: on
    return pipe.materialize()
