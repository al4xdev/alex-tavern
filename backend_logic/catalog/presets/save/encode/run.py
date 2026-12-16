from backend_logic.storage.files import JsonValue

from ...contracts import PresetRecord
from .pipeline import Pipe


def run(initial: PresetRecord) -> dict[str, JsonValue]:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .encode_fields(timestamp_format="iso8601", avatar_encoding="base64")
                    .materialize()
    )
    # fmt: on
