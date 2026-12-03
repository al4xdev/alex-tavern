"""The one journal append mechanism shared by its two writers (llm attempts and events).

Shared because both siblings must keep the exact same durability/confinement policy;
a second copy would be a divergent authority over the same file.
"""

import os
import stat

from backend_logic.storage.files import FileStore

from .encode.contracts import EncodedLine


def append_line(store: FileStore, relative: str, line: EncodedLine) -> int:
    """Caller holds (or, for synchronous event writers, excludes) journal_lock.

    Creates private parents, then one O_APPEND write loop; returns bytes handed to the
    kernel. Source parity: the original appended with write+flush and no fsync, so a
    crash may lose or tear only the final line; readers treat an unterminated final line
    as torn. Existing lines are never rewritten, truncated or reordered. Contains no
    await, so no other coroutine can observe a half-written line.
    """
    path = store.path(relative)
    current = store.root
    for part in path.parent.relative_to(store.root).parts:
        child = current / part
        try:
            child.mkdir(mode=0o700)
        except FileExistsError:
            if not child.is_dir() or child.is_symlink():
                raise NotADirectoryError("Journal parent is not a directory") from None
        current = child
    # Revalidate after mkdir: confinement checks are per access, not per object.
    path = store.path(relative)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Journal must be a regular file")
        view = memoryview(line)
        while view:
            written = os.write(fd, view)
            view = view[written:]
    finally:
        os.close(fd)
    return len(line)
