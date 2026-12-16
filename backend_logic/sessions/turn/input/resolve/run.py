from ..contracts import InputObserver, ResolvedInput
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    observer: InputObserver,
) -> ResolvedInput:
    """Caller owns lock; raw check preceded loading. No history/state write or retry here."""
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .confirm_response()
                .prepare_routing()
                    .observe_submitted(observer=observer)
    )
    await pipe.transform()
    return (
        pipe.resolve_force_and_changes()
            .observe_effective(observer=observer)
                .materialize()
    )
    # fmt: on
