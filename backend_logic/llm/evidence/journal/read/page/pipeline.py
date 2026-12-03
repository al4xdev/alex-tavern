from typing import Self

from backend_logic.storage.files import FileStore

from ...contracts import JournalCorruptError, JournalLine, Page, journal_path
from ..document import decode_line, scan_lines
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        if (
            isinstance(initial.offset, bool)
            or isinstance(initial.limit, bool)
            or initial.offset < 0
            or not 1 <= initial.limit <= 1000
        ):
            raise ValueError("Debug pagination requires offset >= 0 and limit in 1..1000")
        pipe = cls()
        pipe.container.input = initial
        pipe.container.relative = journal_path(initial.session_id)
        return pipe

    def read_page(self, *, store: FileStore) -> Self:
        """Caller holds journal_lock. Offsets count nonblank lines from the file start.

        Unlike tail, a complete invalid line raises JournalCorruptError: analysis tools
        must not silently lose evidence. Only an unterminated FINAL line that does not
        decode is treated as a torn crash append and ignored (appends are not fsynced).
        """
        initial, relative = self.container.input, self.container.relative
        if initial is None or relative is None:
            raise RuntimeError("Journal page requires input")
        entries: list[JournalLine] = []
        index = 0
        for line_number, (raw, terminated) in enumerate(scan_lines(store, relative), start=1):
            if not raw.strip():
                continue
            entry = decode_line(raw)
            if entry is None:
                if not terminated:
                    break
                raise JournalCorruptError(line_number)
            if index >= initial.offset:
                if len(entries) == initial.limit:
                    self.container.page = Page(tuple(entries), initial.offset + initial.limit)
                    return self
                entries.append(entry)
            index += 1
        self.container.page = Page(tuple(entries), None)
        return self

    def materialize(self) -> Page:
        if self.container.page is None:
            raise RuntimeError("Journal page has not been read")
        return self.container.page
