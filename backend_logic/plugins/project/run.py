from .contracts import Input, Workspace
from .pipeline import Pipe


def run(initial: Input) -> Workspace:
    """Write core plus the plan: the same semantics the runtime finder installs."""
    # fmt: off
    return (
        Pipe.get(initial)
            .prepare_workspace()
                .copy_core()
                    .overlay_adds_and_overrides()
                        .compose_wraps()
            .materialize()
    )
    # fmt: on
