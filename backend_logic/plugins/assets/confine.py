"""Containment shared by both asset kinds: a request path never leaves its root."""

from pathlib import Path


def confined_file(root: Path, relative: str) -> Path | None:
    """The regular file `relative` names inside `root`, or None.

    Absolute, empty, `.`/`..`, backslash and NUL components are refused before touching the
    filesystem; links are resolved and the result must still lie inside the resolved root.
    """
    if not relative or relative.startswith("/") or "\\" in relative or "\0" in relative:
        return None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    try:
        base = root.resolve(strict=True)
        target = base.joinpath(*parts).resolve(strict=True)
    except OSError, RuntimeError:
        return None
    if base not in target.parents or not target.is_file():
        return None
    return target
