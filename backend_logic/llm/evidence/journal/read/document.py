"""Line ingestion shared by the two sibling readers (tail and page).

Only json.loads output is narrowed here, at the actual persisted-bytes boundary.
"""

import json
import os
import stat
from collections.abc import Iterator
from typing import TypeGuard

from backend_logic.storage.files import FileStore, JsonValue

from ..contracts import JournalLine


def _reject_constant(name: str) -> None:
    raise ValueError(f"Nonfinite JSON constant {name}")


def _array(value: object) -> TypeGuard[list[object]]:
    return type(value) is list


def _object(value: object) -> TypeGuard[dict[object, object]]:
    return type(value) is dict


def _json(value: object) -> TypeGuard[JsonValue]:
    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if item is None or type(item) in (bool, int, float, str):
            continue
        if _array(item):
            pending.extend(item)
        elif _object(item):
            for key, child in item.items():
                if type(key) is not str:
                    return False
                pending.append(child)
        else:
            return False
    return True


def scan_lines(store: FileStore, relative: str) -> Iterator[tuple[bytes, bool]]:
    """Yield (line without terminator, newline_terminated); missing journal yields nothing.

    Streams the file: memory stays bounded by the caller's retained window, not file size.
    Caller holds journal_lock so no in-process append can be observed half-written.
    """
    path = store.path(relative)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Journal must be a regular file")
        stream = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with stream:
        for raw in stream:
            if raw.endswith(b"\n"):
                yield raw[:-1], True
            else:
                yield raw, False


def decode_line(raw: bytes) -> JournalLine | None:
    """One complete line without its terminator; None means not a JSON object."""
    try:
        value: object = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except ValueError:  # includes JSONDecodeError and UnicodeDecodeError
        return None
    if not _object(value):
        return None
    document: dict[str, JsonValue] = {}
    for key, child in value.items():
        if not isinstance(key, str) or not _json(child):
            return None
        document[key] = child
    return JournalLine(document)
