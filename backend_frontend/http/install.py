"""One-shot install child: boot plugins, open the application lifetime once, then exit.

Run by `start.sh --install` under `supervisor.supervise` as
`python -m backend_frontend.http.install`. Opening the application performs the same
first-start work the server does before serving (the default Experience from the bundled
catalog and the configuration defaults), so the first real start already boots the activated
Experience instead of waiting for a restart. Nothing is served. The boot happens first, as in
`boot.py`, so an existing configuration is loaded with the active plugins' providers
registered; a blamed plugin exits with the boot-retry code and the supervisor retries.
"""

import asyncio
import os
import sys
from pathlib import Path

import backend_logic
from backend_logic.plugins.boot.contracts import BootReport, BootRetry, Input
from backend_logic.plugins.boot.run import run as boot_plugins
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.space.host import current as current_spaces

from .supervisor import BOOT_RETRY_EXIT_CODE


def _core_root() -> Path:
    location = backend_logic.__file__
    if location is None:
        raise RuntimeError("backend_logic must be imported from a source directory")
    return Path(location).resolve().parent.parent


async def _prepare(data_root: Path, boot: BootReport, spaces: SpaceHost) -> None:
    # Imported only after the injection finder, like `boot.py`.
    from backend_frontend.http import server

    async with server.open_app(data_root=data_root, boot=boot, spaces=spaces):
        return None


def main() -> int:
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
    asyncio.run(_prepare(data_root, outcome, current_spaces()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
