import json
import os
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit, urlunsplit

from backend_logic.plugins.journal.contracts import JOURNAL_PATH, AppendInput, PluginEvent
from backend_logic.plugins.journal.lock import JOURNAL_LOCK
from backend_logic.storage.files import FileStore, JsonValue

from .container import Container

_SECRET_WORDS = frozenset({"key", "token", "secret", "password", "authorization", "cookie"})
_CAMEL = re.compile(r"([a-z0-9])([A-Z])")
_WORDS = re.compile(r"[^a-z0-9]+")
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def _secret_key(key: str) -> bool:
    """The key's last word is a secret marker: `api_key`, `apiKey`, `X-Api-Key`, `Cookie`.

    Word-based like the original (`key` or `*_key`), so `monkey` or `tokens` stay readable.
    """
    words = [word for word in _WORDS.split(_CAMEL.sub(r"\1_\2", key).lower()) if word]
    return bool(words) and words[-1] in _SECRET_WORDS


def _strip_query(text: str) -> str:
    """Query strings and fragments routinely carry credentials; keep only the location."""
    if not _URL.match(text) or ("?" not in text and "#" not in text):
        return text
    try:
        parts = urlsplit(text)
    except ValueError:
        return "<redacted>"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _redact(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return {
            key: "<redacted>" if _secret_key(key) else _redact(item) for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return _strip_query(value)
    return value


def _details(details: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    return {
        key: "<redacted>" if _secret_key(key) else _redact(item) for key, item in details.items()
    }


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: AppendInput) -> Self:
        if not initial.event:
            raise ValueError("journal events need a name")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> AppendInput:
        if self.container.input is None:
            raise RuntimeError("appending requires input")
        return self.container.input

    def redact(self) -> Self:
        """Secret-named keys anywhere in the details lose their value; URLs lose queries."""
        self.container.details = _details(self._input().details)
        return self

    def stamp(self) -> Self:
        initial = self._input()
        if self.container.details is None:
            raise RuntimeError("stamping requires redacted details")
        self.container.event = PluginEvent(
            ts=datetime.now(UTC).isoformat(),
            event=initial.event,
            plugin_id=initial.plugin_id,
            details=self.container.details,
        )
        return self

    def encode(self) -> Self:
        """One line; non-JSON or non-finite details fail here, before anything is written."""
        event = self.container.event
        if event is None or self.container.details is None:
            raise RuntimeError("encoding requires a stamped event")
        record: dict[str, JsonValue] = {
            "ts": event.ts,
            "event": event.event,
            "plugin_id": event.plugin_id,
            "details": self.container.details,
        }
        text = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self.container.line = (text + "\n").encode("utf-8")
        return self

    def append(self, *, data_root: Path) -> Self:
        """O_APPEND write of the whole line, then fsync, under the journal lock."""
        line = self.container.line
        if line is None:
            raise RuntimeError("appending requires an encoded line")
        path = FileStore(data_root).path(JOURNAL_PATH)
        with JOURNAL_LOCK:
            path.parent.mkdir(mode=0o700, exist_ok=True)
            fd = os.open(
                path,
                os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
            )
            try:
                written = 0
                while written < len(line):
                    written += os.write(fd, line[written:])
                os.fsync(fd)
            finally:
                os.close(fd)
        self.container.appended = True
        return self

    def materialize(self) -> PluginEvent:
        if self.container.event is None or not self.container.appended:
            raise RuntimeError("append is incomplete")
        return self.container.event
