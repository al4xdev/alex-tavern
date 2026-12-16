import json
import os
import stat
from collections import deque
from pathlib import Path
from typing import Self, TypeGuard

from backend_logic.plugins.contracts import parse_plugin_id
from backend_logic.plugins.journal.contracts import JOURNAL_PATH, Output, PluginEvent, ReadInput
from backend_logic.plugins.journal.lock import JOURNAL_LOCK
from backend_logic.storage.files import FileStore, JsonValue

from .container import Container


def _reject_constant(name: str) -> None:
    raise ValueError(f"non-finite JSON constant {name}")


def _list(value: object) -> TypeGuard[list[object]]:
    return type(value) is list


def _dict(value: object) -> TypeGuard[dict[object, object]]:
    return type(value) is dict


def _json(value: object) -> TypeGuard[JsonValue]:
    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if item is None or type(item) in (bool, int, float, str):
            continue
        if _list(item):
            pending.extend(item)
        elif _dict(item):
            for key, child in item.items():
                if type(key) is not str:
                    return False
                pending.append(child)
        else:
            return False
    return True


def _event(line: bytes) -> PluginEvent | None:
    """A complete line of the exact record shape; anything else is not an event."""
    try:
        value: object = json.loads(line.decode("utf-8"), parse_constant=_reject_constant)
    except ValueError:  # includes JSONDecodeError and UnicodeDecodeError
        return None
    if not _dict(value) or set(value) != {"ts", "event", "plugin_id", "details"}:
        return None
    ts, name, raw_id, raw_details = (
        value["ts"],
        value["event"],
        value["plugin_id"],
        value["details"],
    )
    if not isinstance(ts, str) or not isinstance(name, str) or not isinstance(raw_id, str):
        return None
    plugin_id = parse_plugin_id(raw_id)
    if plugin_id is None or not _dict(raw_details):
        return None
    details: dict[str, JsonValue] = {}
    for key, child in raw_details.items():
        if not isinstance(key, str) or not _json(child):
            return None
        details[key] = child
    return PluginEvent(ts=ts, event=name, plugin_id=plugin_id, details=details)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: ReadInput) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> ReadInput:
        if self.container.input is None:
            raise RuntimeError("reading requires input")
        return self.container.input

    def read_lines(self, *, data_root: Path) -> Self:
        """Newline-terminated lines only: a torn final line is an append still in flight."""
        if self._input().limit <= 0:
            self.container.lines = ()
            return self
        path = FileStore(data_root).path(JOURNAL_PATH)
        with JOURNAL_LOCK:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            except FileNotFoundError:
                self.container.lines = ()
                return self
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError("the plugin journal must be a regular file")
                stream = os.fdopen(fd, "rb")
            except BaseException:
                os.close(fd)
                raise
            with stream:
                lines = tuple(raw[:-1] for raw in stream if raw.endswith(b"\n"))
        self.container.lines = lines
        return self

    def decode_events(self) -> Self:
        initial = self._input()
        lines = self.container.lines
        if lines is None:
            raise RuntimeError("decoding requires read lines")
        newest: deque[PluginEvent] = deque(maxlen=max(initial.limit, 0))
        for line in lines:
            event = _event(line)
            if event is None:
                continue
            if initial.plugin_id is None or event.plugin_id == initial.plugin_id:
                newest.append(event)
        self.container.events = tuple(newest)
        return self

    def materialize(self) -> Output:
        if self.container.events is None:
            raise RuntimeError("reading is incomplete")
        return Output(events=self.container.events)
