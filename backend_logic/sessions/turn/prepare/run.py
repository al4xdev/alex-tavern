from ..input.contracts import InputObserver
from .contracts import Input, PreparedInput
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    observer: InputObserver,
) -> PreparedInput:
    """Caller keeps the session lock through the future whole-input operation.

    Raw check/load preceded this child. No lock handoff, state write, compaction,
    narrative generation or acceptance here.
    """
    # fmt: off
    pipe = Pipe.get(initial).isolate()
    await pipe.resolve_input(observer=observer)
    return (
        pipe.capture_anchor()
            .collect_records()
                .materialize()
    )
    # fmt: on
