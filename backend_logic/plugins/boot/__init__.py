"""Plugin boot of one process: active pointers to an installed finder and a boot report.

The boot closure is everything imported before the finder is installed: this platform
(`backend_logic.plugins.*`), the storage mechanisms it uses (`backend_logic.storage.*`), the
child entry (`backend_frontend.http.boot`) and the supervisor. Planning reads `sys.modules`
at that moment, so none of those can be injection targets.
"""
