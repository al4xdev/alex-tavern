"""Persisted per-session LLM evidence journal: shared path/lock/format authority.

The journal is append-only private owner evidence stored beside, never inside, the
session state document. It is not part of SessionState, undo snapshots, forks or
checkpoints: undo/compaction/restore never rewrite it, fork does not copy it, and
session delete removes it together with the session directory. See README.md.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, NewType

from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue
from backend_logic.storage.locks import LockRegistry
from backend_logic.storage.paths import validate_identity

# Version of the persisted line contract below, independent of SESSION_SCHEMA_VERSION.
JOURNAL_FORMAT_VERSION: Literal[2] = 2

# One decoded journal line: a sanitized external document at the read boundary,
# deliberately NOT re-admitted into Record. Readers that need typed fields decode
# them explicitly (see journal.decode); this type is never a domain record.
JournalLine = NewType("JournalLine", dict[str, JsonValue])

# ISO-8601 UTC wall clock owned by the composition, never read globally here.
type RecordedAt = Callable[[], str]


def journal_path(session_id: SessionId) -> str:
    """Relative store path; identity is validated before any filesystem use."""
    return f"sessions/{validate_identity(session_id)}/debug.jsonl"


def journal_lock(locks: LockRegistry, session_id: SessionId) -> asyncio.Lock:
    """Append/read lock. Order: session lock first (when held), then this one."""
    return locks.named("evidence", validate_identity(session_id))


@dataclass(frozen=True)
class Page:
    entries: tuple[JournalLine, ...]
    # Offset of the next unread line, or None when this page reached the end.
    next_offset: int | None


class JournalCorruptError(ValueError):
    """A complete (newline-terminated) line is not a JSON object; never skipped silently."""

    def __init__(self, line_number: int) -> None:
        super().__init__(f"Invalid debug record at line {line_number}")
        self.line_number = line_number
