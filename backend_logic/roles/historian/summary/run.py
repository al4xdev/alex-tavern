from .contracts import Completed, Input, ModelCall
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall, completed: Completed | None = None) -> str:
    pipe = Pipe.get(initial).build_request()
    if pipe.container.public_events == 0:
        return pipe.keep_summary().materialize()
    await pipe.call_model(call)
    # fmt: off
    return (
        pipe
            .read_summary()
                .normalize_dashes()
                    .notify_completed(completed)
                        .materialize()
    )
    # fmt: on
