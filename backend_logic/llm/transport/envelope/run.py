from ..contracts import ByteCount
from .contracts import EnvelopeResultError, Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    pipe = Pipe.get(initial)
    if initial.envelope == "sse":
        # fmt: off
        (
            pipe
                .check_stream_size(max_bytes=ByteCount(4 * 1024 * 1024))
                    .decode_text(encoding="utf-8-sig")
                        .frame_events()
        )
        # fmt: on
    else:
        pipe.decode_json()
    try:
        return pipe.materialize()
    except Exception as error:
        raise EnvelopeResultError(initial, pipe.container.json, pipe.container.events) from error
