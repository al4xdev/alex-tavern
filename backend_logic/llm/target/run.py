from .contracts import EndpointPolicy, Input, TargetConfiguration
from .pipeline import Pipe


def run(initial: Input, *, policy: EndpointPolicy) -> TargetConfiguration:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .snapshot_defaults()
                    .validate_endpoint(policy=policy)
                        .bind_effective_target()
                            .materialize()
    )
    # fmt: on
