from collections.abc import Callable

from ..contracts import InputFilter, InputObserver, ResolvedInput
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    input_filter: InputFilter,
    observer: InputObserver,
    new_operation_id: Callable[[], str],
) -> ResolvedInput:
    """Caller owns lock; raw check preceded loading. No history/state write or retry here."""
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .confirm_response()
                .prepare_routing()
                    .observe_submitted(observer=observer)
    )
    await pipe.transform(input_filter=input_filter, new_operation_id=new_operation_id)
    return (
        pipe.resolve_force_and_changes()
            .observe_effective(observer=observer)
                .materialize()
    )
    # fmt: on
