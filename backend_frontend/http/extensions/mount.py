from fastapi import FastAPI

from . import run as collecting

# First path segments under /plugins/<id>/ that belong to the platform's own routes.
RESERVED_SEGMENTS = frozenset(
    {"config", "observe", "assets", "activate", "deactivate", "installations"}
)


def register_extension_routers(app: FastAPI) -> None:
    """Mount every plugin router before the static catch-all, refusing platform paths."""
    for item in collecting.run():
        for route in item.router.routes:
            # Starlette's BaseRoute declares no `path`; every mountable route carries one.
            path = getattr(route, "path", None)
            if (
                not isinstance(path, str)
                or not path.startswith("/")
                or path.lstrip("/").split("/", 1)[0] in RESERVED_SEGMENTS
            ):
                raise ValueError(f"Plugin {item.plugin_id} router path {path!r} is not allowed")
        app.include_router(item.router, prefix=f"/plugins/{item.plugin_id}")
