from ..contracts import RuntimeState
from .contracts import ChangeError, Input, Output
from .pipeline import Pipe


def run(initial: Input, *, runtime: RuntimeState) -> Output:
    with runtime.config_lock:
        pipe = Pipe.get(initial, runtime=runtime)
        try:
            # fmt: off
            return (
                pipe.require_available()
                    .persist()
                        .prepare_binding()
                            .publish()
                                .materialize()
            )
            # fmt: on
        except Exception as error:
            raise ChangeError(
                pipe.container.stage, pipe.container.effects, published=pipe.container.published
            ) from error
