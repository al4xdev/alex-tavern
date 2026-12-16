"""The record source is explicit; this child never performs fallback or acquires locks."""

from backend_logic.storage.files import FileStore

from ...contracts import RecordRead
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input, *, store: FileStore) -> RecordRead:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .resolve_path(suffix=".json")
                    .read_document(store=store)
                        .decode_record(schema_version=1)
                            .materialize()
    )
    # fmt: on
