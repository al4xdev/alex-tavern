from collections import deque
from typing import Self

from backend_logic.storage.files import FileStore

from ...contracts import JournalLine, journal_path
from ..document import decode_line, scan_lines
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        if isinstance(initial.limit, bool) or not 1 <= initial.limit <= 1000:
            raise ValueError("Debug log limit must be in 1..1000")
        pipe = cls()
        pipe.container.input = initial
        pipe.container.relative = journal_path(initial.session_id)
        return pipe

    def read_window(self, *, store: FileStore) -> Self:
        """Caller holds journal_lock. Keep only the last `limit` nonblank raw lines."""
        initial, relative = self.container.input, self.container.relative
        if initial is None or relative is None:
            raise RuntimeError("Journal tail requires input")
        window: deque[bytes] = deque(maxlen=initial.limit)
        for raw, _terminated in scan_lines(store, relative):
            if raw.strip():
                window.append(raw)
        self.container.window = tuple(window)
        return self

    def decode(self) -> Self:
        """Source read_entries parity: skip lines that are not JSON objects (torn/corrupt).

        Skipping can return fewer than `limit` entries; exhaustive evidence readers
        must use the page reader, which fails instead.
        """
        window = self.container.window
        if window is None:
            raise RuntimeError("Journal tail decoding requires a read window")
        entries: list[JournalLine] = []
        for raw in window:
            entry = decode_line(raw)
            if entry is not None:
                entries.append(entry)
        self.container.entries = tuple(entries)
        return self

    def materialize(self) -> tuple[JournalLine, ...]:
        if self.container.entries is None:
            raise RuntimeError("Journal tail has not been decoded")
        return self.container.entries
