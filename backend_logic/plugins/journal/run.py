from backend_logic.storage.files import FileStore

from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input, *, store: FileStore) -> Output:
    """Append or read sanitized plugin lifecycle events."""
    return Pipe.get(initial).execute(store=store).materialize()
