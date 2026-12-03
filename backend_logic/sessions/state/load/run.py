from backend_logic.storage.files import FileStore

from ..contracts import SessionId
from .contracts import Output
from .pipeline import Pipe


def run(initial: SessionId, *, store: FileStore) -> Output:
    """Caller owns the session lock and its validated identity for this entire load."""
    # fmt: off
    return (
        Pipe.get(initial)
            .read_document(store=store)
                .decode()
                    .materialize()
    )
    # fmt: on
