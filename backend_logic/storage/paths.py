"""Filesystem confinement for storage mechanisms, not a hostile-writer sandbox.

The runtime owns its root and all writers must cooperate. Checks reject existing
symlinks (including dangling links and root ancestors); they cannot prevent an
untrusted process from swapping ancestors between filesystem system calls.
"""

import re
import stat
from pathlib import Path

_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")


class UnsafePathError(ValueError):
    """A path or identity cannot be used within the declared storage boundary."""


def validate_identity(value: str) -> str:
    """Validate an opaque, case-sensitive ID, never normalize a display name."""
    if not isinstance(value, str) or not _IDENTITY.fullmatch(value):
        raise UnsafePathError("Identity must contain 1-128 portable ASCII characters")
    return value


def _reject_symlinks(path: Path) -> None:
    for part in (*reversed(path.parents), path):
        try:
            mode = part.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise UnsafePathError("Storage paths must not contain symlinks")


def absolute_root(root: Path) -> Path:
    """Accept an explicit absolute root without env, CWD, mkdir or link resolution.

    Missing roots are valid declarations. FileStore requires an existing root;
    creating a runtime's roots belongs to explicit application composition.
    """
    root = Path(root)
    if not root.is_absolute() or ".." in root.parts or root.anchor != "/":
        raise UnsafePathError("Storage root must be an absolute path without traversal")
    _reject_symlinks(root)
    return root


def confined_path(root: Path, relative: str) -> Path:
    """Validate a relative path on every access, not only at object construction."""
    if not isinstance(relative, str) or not relative:
        raise UnsafePathError("Storage path must be a nonempty relative string")
    parts = relative.split("/")
    if any(part in {"", ".", ".."} for part in parts) or any(
        character in relative for character in ("\\", "\0", ":")
    ):
        raise UnsafePathError("Storage path contains an invalid component")
    path = root.joinpath(*parts)
    _reject_symlinks(path)
    return path
