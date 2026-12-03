"""Exclusive lock over D/.dumps/parity/runs so concurrent harness runs serialize.

drive.py rewrites run directories and compare.py reads them; two invocations
interleaving (e.g. two agents running parity.py at once) would compare a half
rewritten run. parity.py takes the lock for its whole pipeline and marks its
children through PARITY_RUNS_LOCKED so they do not try to take it again.
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

RUNS = Path(__file__).resolve().parent.parent.parent / ".dumps" / "parity" / "runs"
HELD = "PARITY_RUNS_LOCKED"


@contextmanager
def runs_lock() -> Iterator[None]:
    if os.environ.get(HELD) == "1":
        yield
        return
    RUNS.mkdir(parents=True, exist_ok=True)
    with (RUNS / ".lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("waiting for another parity run to release runs.lock ...", flush=True)
            fcntl.flock(handle, fcntl.LOCK_EX)
        os.environ[HELD] = "1"
        try:
            yield
        finally:
            del os.environ[HELD]
            fcntl.flock(handle, fcntl.LOCK_UN)
