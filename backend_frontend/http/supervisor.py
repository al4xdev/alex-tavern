"""The real parent process: runs the HTTP child and relaunches it on request.

Injection is process-wide, so plugin activation changes need a new process. The child
(`backend_frontend.http.boot`) exits with `RESTART_EXIT_CODE` to be relaunched, or with
`BOOT_RETRY_EXIT_CODE` after recording a boot blame so the next boot excludes the blamed
plugin. Any other status ends supervision with that status.

The child runs in its own process group, so a terminal's SIGINT reaches only this parent,
which forwards it once (a server typically treats a second SIGINT as "force quit").
"""

import signal
import subprocess
import sys
from collections.abc import Sequence
from types import FrameType

RESTART_EXIT_CODE = 75
BOOT_RETRY_EXIT_CODE = 76


def _exit_status(returncode: int) -> int:
    # A child killed by a signal reports -signum; shells report 128 + signum.
    return 128 - returncode if returncode < 0 else returncode


def supervise(command: Sequence[str], *, boot_retries: int) -> int:
    """Run `command` until it exits with a status other than restart or boot retry.

    `boot_retries` bounds consecutive boot retries: each retry excludes at least one more
    plugin, so a correct boot converges well before; the bound only stops a broken blame
    record from looping forever. A restart resets the count. After SIGINT or SIGTERM is
    forwarded, the child's next exit ends supervision whatever its status.
    """
    # Shared with the signal handler: the signals received and the child now running.
    stop: list[int] = []
    running: list[subprocess.Popen[bytes]] = []

    def forward(signum: int, frame: FrameType | None) -> None:
        del frame
        stop.append(signum)
        if running and running[0].poll() is None:
            running[0].send_signal(signum)

    previous = {
        signum: signal.signal(signum, forward) for signum in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        retries = 0
        while True:
            if stop:
                return 128 + stop[0]
            child = subprocess.Popen(list(command), process_group=0)
            running[:] = [child]
            if stop and child.poll() is None:
                # The signal arrived between the check and the spawn.
                child.send_signal(stop[0])
            status = child.wait()
            if stop:
                return _exit_status(status)
            if status == RESTART_EXIT_CODE:
                retries = 0
                continue
            if status == BOOT_RETRY_EXIT_CODE and retries < boot_retries:
                retries += 1
                continue
            return _exit_status(status)
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def main() -> int:
    return supervise([sys.executable, "-m", "backend_frontend.http.boot"], boot_retries=32)


if __name__ == "__main__":
    raise SystemExit(main())
