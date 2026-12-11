"""Child process entry: boot plugins, then import and serve the HTTP application.

Run as `python -m backend_frontend.http.boot` by the supervisor. Nothing here runs on
import. The server module is imported only after the injection finder is installed, so every
core module it pulls in resolves through the plan.
"""

import os
import sys
from pathlib import Path

import backend_logic
from backend_logic.plugins.boot.contracts import BootRetry, Input
from backend_logic.plugins.boot.run import run as boot_plugins
from backend_logic.plugins.space.host import current as current_spaces

from .supervisor import BOOT_RETRY_EXIT_CODE


def _core_root() -> Path:
    location = backend_logic.__file__
    if location is None:
        raise RuntimeError("backend_logic must be imported from a source directory")
    return Path(location).resolve().parent.parent


def main() -> int:
    # The same data root resolution as the server (`ROLEPLAY_DATA_DIR`, else `.data`).
    raw_data_dir = os.environ.get("ROLEPLAY_DATA_DIR")
    data_root = Path(os.path.abspath(raw_data_dir or ".data"))
    data_root.mkdir(parents=True, exist_ok=True)
    outcome = boot_plugins(Input(data_root=data_root, core_root=_core_root()))
    if isinstance(outcome, BootRetry):
        blame = outcome.blame
        print(
            f"plugin boot: {', '.join(blame.blamed)} raised while importing {blame.module} "
            f"({blame.message}); retrying without it",
            file=sys.stderr,
        )
        return BOOT_RETRY_EXIT_CODE
    # Imported only now, after the finder: see the module docstring.
    from backend_frontend.http import server

    # The boot report, data root and the spaces host plugin code uses go to the application
    # explicitly, so the config routes share the plugins' locks. Its status is the restart
    # code when `/plugins/restart` asked for a new process.
    return server.main(data_root=data_root, boot=outcome, spaces=current_spaces())


if __name__ == "__main__":
    raise SystemExit(main())
