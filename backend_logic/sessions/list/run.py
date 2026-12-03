from backend_logic.storage.files import FileStore

from .contracts import Input, SessionSummary
from .pipeline import Pipe


def run(initial: Input, *, store: FileStore) -> list[SessionSummary]:
    """Source `list_sessions` (store/sessions.py 145..202)."""
    return Pipe.get(initial).scan(store=store).sort().materialize()
