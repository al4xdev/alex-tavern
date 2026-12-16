from backend_logic.plugins.inject.contracts import EventSink

from .contracts import FallbackState, Input, RunCallable
from .pipeline import Pipe


def run(initial: Input, *, events: EventSink, fallback: FallbackState) -> RunCallable:
    """Compose wrappers inner to outer; raise WrapContractError naming the offending plugin."""
    # fmt: off
    return (
        Pipe.get(initial)
            .read_shape()
                .compose(events=events, fallback=fallback)
            .materialize()
    )
    # fmt: on
