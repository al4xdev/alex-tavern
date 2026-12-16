"""Owner-tool access to persisted session evidence through the application's own readers.

Shared by every tool that inspects a session offline or over HTTP (replay, playtest,
transcript, memory analysis, MCP). Journal files are read with the journal page reader
(format 2: a complete invalid line fails, only a torn final line is ignored) and state
documents with the session state read/decode runs, so a tool never keeps a second parser
of either contract. Lines stay sanitized external documents (`JournalLine`); the
accessors below narrow only the fields owner tools inspect, never re-admitting a record.
"""

from dataclasses import dataclass
from pathlib import Path

from backend_logic.llm.evidence.journal.contracts import JOURNAL_FORMAT_VERSION, JournalLine
from backend_logic.llm.evidence.journal.read.page.contracts import Input as PageInput
from backend_logic.llm.evidence.journal.read.page.run import run as read_page
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.decode.contracts import Input as DecodeInput
from backend_logic.sessions.state.decode.run import run as decode_state_document
from backend_logic.sessions.state.read.run import run as read_session_state
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry
from backend_logic.storage.paths import validate_identity

# The journal page reader's own upper bound (source MAX_READ_LIMIT).
PAGE_LIMIT = 1000


class EvidenceError(ValueError):
    """Evidence cannot be located or does not have the current shape."""


def admit_json(value: object) -> JsonValue:
    """Narrow one decoded JSON value (HTTP body) at the tool's ingestion boundary."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        return [admit_json(item) for item in value]
    if isinstance(value, dict):
        admitted: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise EvidenceError("JSON object keys must be strings")
            admitted[key] = admit_json(item)
        return admitted
    raise EvidenceError(f"Not a JSON value: {type(value).__name__}")


def read_json_file(path: Path) -> JsonValue:
    """Strict storage JSON reader (duplicate keys and nonfinite numbers rejected)."""
    resolved = path.expanduser().resolve()
    return FileStore(resolved.parent).read_json(resolved.name)


def json_object(value: JsonValue, label: str) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise EvidenceError(f"{label} must be a JSON object")
    return value


@dataclass(frozen=True)
class SessionFiles:
    """`<root>/sessions/<session_id>/`: the data-root layout and the playtest export layout."""

    root: Path
    session_id: SessionId

    @property
    def directory(self) -> Path:
        return self.root / "sessions" / self.session_id


def session_files(path: Path) -> SessionFiles:
    """Accept a session directory or its `debug.jsonl`/`state.json` file."""
    resolved = path.expanduser().resolve()
    directory = resolved.parent if resolved.name in ("debug.jsonl", "state.json") else resolved
    if directory.parent.name != "sessions":
        raise EvidenceError(f"Expected <root>/sessions/<session_id>/, got {directory}")
    return SessionFiles(directory.parent.parent, SessionId(validate_identity(directory.name)))


async def read_journal(files: SessionFiles) -> list[JournalLine]:
    """Every line of one session journal, in append order (missing journal: empty)."""
    store = FileStore(files.root)
    locks = LockRegistry()
    lines: list[JournalLine] = []
    offset = 0
    while True:
        page = await read_page(
            PageInput(files.session_id, offset, PAGE_LIMIT), store=store, locks=locks
        )
        lines.extend(page.entries)
        if page.next_offset is None:
            return lines
        offset = page.next_offset


async def read_state(files: SessionFiles) -> SessionState:
    store = FileStore(files.root)
    loaded = await read_session_state(files.session_id, store=store, locks=LockRegistry())
    if loaded.state is None:
        raise EvidenceError(f"No session state in {files.directory}")
    return loaded.state


def decode_state(document: JsonValue, session_id: str) -> SessionState:
    """Decode a canonical state document (e.g. analysis_state) with the session codec."""
    return decode_state_document(DecodeInput(document, SessionId(session_id)))


# Line accessors. Every one tolerates a missing/mistyped field by returning None/empty:
# the journal is sanitized evidence, and owner analysis must still see the other lines.


def field_object(document: dict[str, JsonValue], key: str) -> dict[str, JsonValue] | None:
    value = document.get(key)
    return value if isinstance(value, dict) else None


def field_string(document: dict[str, JsonValue], key: str) -> str | None:
    value = document.get(key)
    return value if isinstance(value, str) else None


def field_int(document: dict[str, JsonValue], key: str) -> int | None:
    value = document.get(key)
    return value if type(value) is int else None


def field_number(document: dict[str, JsonValue], key: str) -> float | None:
    value = document.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def is_attempt(line: JournalLine) -> bool:
    """One evidence phase of one LLM attempt (format 2)."""
    return line.get("evidence_version") == JOURNAL_FORMAT_VERSION and (
        line.get("kind") == "llm_attempt"
    )


def is_event(line: JournalLine, agent: str) -> bool:
    return (
        line.get("evidence_version") == JOURNAL_FORMAT_VERSION
        and line.get("kind") == "event"
        and line.get("agent") == agent
    )


def is_dispatched(line: JournalLine) -> bool:
    """Exactly one `post_dispatch` line exists per physically dispatched attempt."""
    return is_attempt(line) and line.get("phase") == "post_dispatch"


def attempt_failed(line: JournalLine) -> bool:
    response = field_object(line, "response")
    return response is None or response.get("failure_kind") is not None


def successful_content(line: JournalLine) -> str | None:
    """The accepted model content of a dispatched attempt, else None."""
    if not is_dispatched(line):
        return None
    response = field_object(line, "response")
    if response is None or response.get("failure_kind") is not None:
        return None
    return field_string(response, "content")


def agent_of(line: JournalLine) -> str:
    return field_string(line, "agent") or ""


def request_of(line: JournalLine) -> dict[str, JsonValue] | None:
    return field_object(line, "request")


def prompt_text(line: JournalLine) -> str:
    """The effective adapted messages' text contents of one attempt, joined."""
    request = request_of(line)
    messages = request.get("messages") if request is not None else None
    if not isinstance(messages, list):
        return ""
    parts: list[str] = []
    for message in messages:
        if isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, str):
                parts.append(content)
    return "\n".join(parts)


def wire_response_format(body: JsonValue) -> str | None:
    """`response_format.type` of an OpenAI-compatible wire body; None means plain text."""
    if not isinstance(body, dict):
        return None
    response_format = body.get("response_format")
    if not isinstance(response_format, dict):
        return None
    value = response_format.get("type")
    return value if isinstance(value, str) else None


def recorded_response_format(line: JournalLine) -> str | None:
    request = request_of(line)
    return wire_response_format(request.get("body") if request is not None else None)


# Lines that end one attempt: its dispatch, or the authorization refusal/cancellation that
# prevented it. `pre_credentials`/`pre_dispatch` lines precede these and are not counted.
TERMINAL_PHASES = frozenset(
    {"post_dispatch", "credentials_rejected", "credentials_failed", "cancelled"}
)


def is_terminal_attempt(line: JournalLine) -> bool:
    return is_attempt(line) and line.get("phase") in TERMINAL_PHASES
