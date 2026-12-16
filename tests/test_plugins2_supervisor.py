"""The supervisor is the real parent: relaunch on restart/boot-retry, forward signals.

Children are tiny Python commands that record each launch in a file and exit with the next
scripted status; no server is started.
"""

import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from test_plugins2_fakes import REPOSITORY

from backend_frontend.http.supervisor import BOOT_RETRY_EXIT_CODE, RESTART_EXIT_CODE, supervise

_SCRIPTED_CHILD = """
    import sys
    from pathlib import Path

    log = Path(sys.argv[1])
    statuses = [int(item) for item in sys.argv[2].split(",")]
    launches = len(log.read_text().splitlines()) if log.exists() else 0
    with log.open("a") as handle:
        handle.write(f"{launches}\\n")
    raise SystemExit(statuses[min(launches, len(statuses) - 1)])
"""


def _child(log: Path, *statuses: int) -> list[str]:
    return [
        sys.executable,
        "-c",
        textwrap.dedent(_SCRIPTED_CHILD),
        str(log),
        ",".join(str(status) for status in statuses),
    ]


def _launches(log: Path) -> int:
    return len(log.read_text().splitlines())


def test_relaunches_on_restart_and_boot_retry_then_exits_with_child_status(
    tmp_path: Path,
) -> None:
    log = tmp_path / "launches"
    command = _child(log, RESTART_EXIT_CODE, BOOT_RETRY_EXIT_CODE, RESTART_EXIT_CODE, 3)
    assert supervise(command, boot_retries=1) == 3
    assert _launches(log) == 4


def test_consecutive_boot_retries_are_bounded(tmp_path: Path) -> None:
    log = tmp_path / "launches"
    assert supervise(_child(log, BOOT_RETRY_EXIT_CODE), boot_retries=2) == BOOT_RETRY_EXIT_CODE
    assert _launches(log) == 3


def test_a_clean_exit_ends_supervision(tmp_path: Path) -> None:
    log = tmp_path / "launches"
    assert supervise(_child(log, 0), boot_retries=5) == 0
    assert _launches(log) == 1


_SUPERVISOR = """
    import sys
    from backend_frontend.http.supervisor import supervise

    raise SystemExit(supervise([sys.executable, "-c", sys.argv[1], sys.argv[2]], boot_retries=3))
"""

# Exits with the restart code on SIGTERM: a forwarded stop must still end supervision.
_SERVING_CHILD = """
import os
import signal
import sys
import time
from pathlib import Path

log = Path(sys.argv[1])

def stop(signum, frame):
    # Its own process group: a terminal's signals reach only the supervisor.
    with log.open("a") as handle:
        handle.write(f"signal {signum} own-group {os.getpgid(0) == os.getpid()}\\n")
    raise SystemExit(75)

signal.signal(signal.SIGTERM, stop)
with log.open("a") as handle:
    handle.write("started\\n")
while True:
    time.sleep(0.05)
"""


def test_sigterm_is_forwarded_once_and_ends_supervision(tmp_path: Path) -> None:
    log = tmp_path / "child.log"
    supervisor = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(_SUPERVISOR), _SERVING_CHILD, str(log)],
        cwd=REPOSITORY,
        env={**os.environ, "PYTHONPATH": str(REPOSITORY)},
    )
    try:
        deadline = time.monotonic() + 30
        while not (log.exists() and "started" in log.read_text()):
            assert time.monotonic() < deadline, "child never started"
            assert supervisor.poll() is None, "supervisor exited early"
            time.sleep(0.05)
        supervisor.send_signal(signal.SIGTERM)
        status = supervisor.wait(timeout=30)
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
            supervisor.wait()
    lines = log.read_text().splitlines()
    assert status == RESTART_EXIT_CODE
    assert lines == ["started", f"signal {int(signal.SIGTERM)} own-group True"]
