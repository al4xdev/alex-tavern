"""Entry point Chaquopy calls to run the backend inside the Android app.

Everything here exists so a failure is *visible*. A bare server start sends
its traceback to the Chaquopy stderr bridge only, where it is easy to miss and
often truncated; without a stacktrace nobody can tell an import error apart from
a bind failure apart from no network. So every path also lands in
``<filesDir>/bootstrap.log``, which MainActivity renders on screen and
``adb shell run-as ... cat files/bootstrap.log`` reads off a connected device.

Android has no supervisor process: this runs the same plugin boot and server
entry as ``backend_frontend.http.boot`` in the app process, and a plugin
restart is the Activity's restart relay (``android-bridge.js``) instead of
exit code 75.
"""

from __future__ import annotations

import logging
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8889


def _log_path() -> Path | None:
    """Sibling of the data dir, matching where MainActivity writes its log."""
    data_dir = os.environ.get("ROLEPLAY_DATA_DIR")
    if not data_dir:
        return None
    return Path(data_dir).parent / "bootstrap.log"


def log(message: str) -> None:
    """Append to the on-device bootstrap log and mirror it to stderr."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    line = f"[{stamp}] runner: {message}"
    print(line, file=sys.stderr, flush=True)
    path = _log_path()
    if path is None:
        return
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError as error:
        # Never let logging be the thing that takes the server down.
        print(f"{line} (bootstrap.log unwritable: {error})", file=sys.stderr, flush=True)


def start_server(data_dir: str) -> None:
    """Boot plugins and serve in the calling thread, reporting whatever goes wrong.

    The Android boundary passes ``filesDir/data`` explicitly. Mutating a Python
    mapping through Chaquopy's generic ``PyObject.put`` does not update
    ``os.environ``; configure it here before importing any application module.
    The server reads ``HOST`` and ``PORT`` like under the desktop supervisor.

    Catching ``BaseException`` is deliberate: uvicorn raises ``SystemExit`` when
    the port is already bound or the app fails to import, and that is exactly
    the case this log exists to capture.
    """
    os.environ["ROLEPLAY_DATA_DIR"] = data_dir
    os.environ["HOST"] = HOST
    os.environ["PORT"] = str(PORT)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    try:
        log(f"python {sys.version.split()[0]} | data dir {data_dir}")

        import backend_logic
        from backend_logic.plugins.boot.contracts import BootRetry, Input
        from backend_logic.plugins.boot.run import run as boot_plugins
        from backend_logic.plugins.space.host import current as current_spaces

        location = backend_logic.__file__
        if location is None:
            raise RuntimeError("backend_logic must be extracted as a source directory")
        core_root = Path(location).resolve().parent.parent
        data_root = Path(os.path.abspath(data_dir))
        data_root.mkdir(parents=True, exist_ok=True)

        outcome = boot_plugins(Input(data_root=data_root, core_root=core_root))
        if isinstance(outcome, BootRetry):
            # The blame is recorded, so the next process launch boots without the
            # plugin; this process already imported part of it and cannot retry.
            blame = outcome.blame
            log(
                f"plugin boot: {', '.join(blame.blamed)} raised while importing "
                f"{blame.module} ({blame.message}); relaunch the app to boot without it"
            )
            return

        # Imported only after the injection finder, like backend_frontend.http.boot.
        from backend_frontend.http import server

        # Whether Chaquopy extracts the non-.py files under backend_frontend/static
        # decides if the frontend can be served over HTTP; MainActivity falls back
        # to the APK assets when it cannot. Record which way it went.
        static_dir = Path(server.__file__).resolve().parent.parent / "static"
        if static_dir.is_dir():
            log(f"static dir {static_dir} present ({len(list(static_dir.iterdir()))} entries)")
        else:
            log(f"static dir {static_dir} MISSING; frontend will fall back to APK assets")

        log(f"plugins booted, binding {HOST}:{PORT}")
        status = server.main(data_root=data_root, boot=outcome, spaces=current_spaces())
        log(f"server returned status {status}; server stopped")
    except BaseException:
        log("server failed:\n" + traceback.format_exc())
        raise
