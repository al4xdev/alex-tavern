"""One process-local asynchronous lock registry owned by each runtime.

Every session read and mutation, including delete/fork/undo, uses session(id).
Named records and evidence append/read use named(namespace, name). No lock is
acquired implicitly by a file mechanism. Children executing within a transaction
must not acquire that transaction's lock again: asyncio.Lock is NOT reentrant.

Caller-owned ordering (documented, not dynamically enforced): acquire session
locks first in lexical ID order, then named locks in (namespace, name) order;
release in reverse order. A child needing earlier locks must instead have the
parent acquire the full set. Never await another operation that needs your lock.

Strong references deliberately live for the runtime lifetime. Deleting a record
must NOT evict its lock: a waiter or retained reference could otherwise overlap a
new lock. No reset/eviction API exists. This trades bounded-by-distinct-keys memory
for stable identity. The runtime must constrain admitted resource identities.
A registry belongs to one event loop and must not be shared across threads or
processes. Multi-process deployments require a separate coordination design.
"""

import asyncio

from .paths import validate_identity


class LockRegistry:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._locks: dict[tuple[str, ...], asyncio.Lock] = {}

    def _get(self, key: tuple[str, ...]) -> asyncio.Lock:
        # No await occurs during lookup/creation, so one event loop cannot race
        # two factories. Reject other loops even for currently uncontended locks.
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        elif self._loop is not loop:
            raise RuntimeError("A LockRegistry belongs to exactly one event loop")
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def session(self, session_id: str) -> asyncio.Lock:
        return self._get(("session", validate_identity(session_id)))

    def named(self, namespace: str, name: str) -> asyncio.Lock:
        """Exact Unicode record names, not filenames; no stripping/case folding.

        Names may contain spaces and punctuation. Empty/whitespace-only strings
        and control characters are rejected. Filesystem identities are validated
        separately by the owning case of use; a lock name grants no path access.
        """
        validate_identity(namespace)
        if (
            not isinstance(name, str)
            or not name.strip()
            or any(ord(character) < 32 or ord(character) == 127 for character in name)
        ):
            raise ValueError("Named lock requires a nonempty name without control characters")
        return self._get(("named", namespace, name))
