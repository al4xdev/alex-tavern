import httpx

from ..contracts import ByteCount, CapturedResponse, CaptureResultError
from .pipeline import Pipe


async def run(initial: httpx.Response) -> CapturedResponse:
    pipe = Pipe.get(initial)
    await pipe.read_chunks(max_bytes=ByteCount(4 * 1024 * 1024))
    if pipe.container.chunks is None or pipe.container.byte_count is None:
        raise RuntimeError("capture completed without recovery data")
    try:
        return pipe.describe_response().materialize()
    except Exception as error:
        raise CaptureResultError(
            initial, tuple(pipe.container.chunks), pipe.container.byte_count
        ) from error
