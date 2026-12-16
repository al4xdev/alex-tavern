"""Plugin lifecycle, Experience and catalog routes (docs/design/plugins2.md section 6).

The wire is the original's (`src/main.py` 1146-1370, inventory section 2), so the unchanged
Plugin Center, plugin runtime and API module work. Every case of use is a logical run under
`backend_logic.plugins`; this module only parses request values, maps refusals to status
codes and encodes results.

Plugins 2 manifests are encoded in the original manifest document shape: `dependencies` are
the `requires` (never optional), `entrypoints.backend` lists the injections as
`"<mode> <target>"` (None without any) and `entrypoints.frontend` is the frontend entry, so the
review dialogs show where code enters and an update review flags changed injections. The
original `priority` is gone; `namespace` and `settings` are added.

Lifecycle runs are blocking file and subprocess work: handlers without a raw body are plain
functions (FastAPI runs them in its thread pool); the others read the body and hand the run
to the thread pool themselves.
"""

import math
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from backend_logic.plugins.assets.experience.run import run as experience_asset
from backend_logic.plugins.assets.plugin.contracts import Input as AssetInput
from backend_logic.plugins.assets.plugin.run import run as plugin_asset
from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.catalog.contracts import Catalog
from backend_logic.plugins.catalog.run import run as read_catalog
from backend_logic.plugins.config.read.run import run as read_config
from backend_logic.plugins.config.write.contracts import Input as ConfigInput
from backend_logic.plugins.config.write.run import run as write_config
from backend_logic.plugins.environment.contracts import EnvironmentBuildError, EnvironmentReport
from backend_logic.plugins.experiences.activate.contracts import Input as ExperienceInput
from backend_logic.plugins.experiences.activate.run import run as activate_experience
from backend_logic.plugins.experiences.contracts import (
    Experience,
    ExperienceError,
    parse_experience_id,
)
from backend_logic.plugins.experiences.list.run import run as list_experiences
from backend_logic.plugins.experiences.save.contracts import Input as SaveInput
from backend_logic.plugins.experiences.save.run import run as save_experience
from backend_logic.plugins.experiences.sync.run import run as sync_experiences
from backend_logic.plugins.journal.contracts import ReadInput
from backend_logic.plugins.journal.read.run import run as read_events
from backend_logic.plugins.observe.contracts import Input as ObserveInput
from backend_logic.plugins.observe.run import run as observe
from backend_logic.plugins.package.contracts import PluginManifest, Requirement
from backend_logic.plugins.status.contracts import Input as StatusInput
from backend_logic.plugins.status.run import run as read_status
from backend_logic.plugins.store import request as parse
from backend_logic.plugins.store.activate.contracts import Input as ActivateInput
from backend_logic.plugins.store.activate.run import run as activate
from backend_logic.plugins.store.contracts import (
    Installation,
    InstallationKey,
    Installed,
    InventoryEntry,
    ManifestDiff,
    StoreError,
)
from backend_logic.plugins.store.curated.contracts import Input as CuratedInput
from backend_logic.plugins.store.curated.run import run as install_curated
from backend_logic.plugins.store.deactivate.run import run as deactivate
from backend_logic.plugins.store.inspect.run import run as inspect_archive
from backend_logic.plugins.store.install.run import run as install_archive
from backend_logic.plugins.store.uninstall.contracts import Input as UninstallInput
from backend_logic.plugins.store.uninstall.run import run as uninstall
from backend_logic.plugins.store.update.contracts import Input as UpdateInput
from backend_logic.plugins.store.update.run import run as update_curated

from .commands import catalog_documents
from .contracts import (
    AppDependencies,
    JsonValue,
    PluginActivationBody,
    PluginInstallBody,
    PluginPlatform,
    PluginUpdateBody,
)

# The original upload bound; the body is refused while it streams, never buffered whole.
_MAX_ZIP_BYTES = 100 * 1024 * 1024

# Every refusal a lifecycle run raises for people; each answers 422 with its message.
_REFUSALS = (StoreError, ExperienceError, EnvironmentBuildError, OSError)


def _refused(error: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(error))


# ---------------------------------------------------------------------------------------------
# Ingestion of raw JSON bodies (observe, config, Experience documents).


def _admit(value: object) -> JsonValue:
    """Rebuild a decoded JSON value with its precise type; non-finite numbers are refused."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return value
    if isinstance(value, list):
        return [_admit(item) for item in value]
    if isinstance(value, dict):
        admitted: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("JSON object keys must be strings")
            admitted[key] = _admit(item)
        return admitted
    raise ValueError("body is not JSON")


async def _json_body(request: Request) -> JsonValue:
    try:
        decoded: object = await request.json()
        return _admit(decoded)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=f"Invalid JSON body: {error}") from None


# ---------------------------------------------------------------------------------------------
# Wire encoding.


def _requirement(item: Requirement) -> dict[str, JsonValue]:
    return {"plugin_id": item.plugin_id, "version": item.constraint.text, "optional": False}


def _entrypoints(manifest: PluginManifest) -> dict[str, JsonValue]:
    backend: list[JsonValue] = [f"{item.mode} {item.target}" for item in manifest.injections]
    return {
        "backend": backend or None,
        "frontend": None if manifest.frontend is None else str(manifest.frontend.entry),
    }


def _settings(manifest: PluginManifest) -> list[JsonValue]:
    """Declared settings as the generic Plugin Center form fields."""
    return [
        {
            "key": item.key,
            "type": "boolean",
            "label": _label(item.label.en, item.label.pt_br),
            "default": item.default,
        }
        for item in manifest.settings
    ]


def _manifest(manifest: PluginManifest) -> dict[str, JsonValue]:
    return {
        "schema_version": manifest.schema_version,
        "plugin_id": manifest.plugin_id,
        "namespace": manifest.namespace,
        "name": manifest.name,
        "version": str(manifest.version),
        "description": manifest.description,
        "license": manifest.license,
        "authors": list(manifest.authors),
        "permissions": list(manifest.permissions),
        "entrypoints": _entrypoints(manifest),
        "dependencies": [_requirement(item) for item in manifest.requires],
        "before": list(manifest.order.before),
        "after": list(manifest.order.after),
        "python_dependencies": list(manifest.python_dependencies),
        "settings": _settings(manifest),
    }


def _label(en: str, pt_br: str | None) -> dict[str, JsonValue]:
    label: dict[str, JsonValue] = {"en": en}
    if pt_br is not None:
        label["pt-BR"] = pt_br
    return label


def _diff(diff: ManifestDiff) -> dict[str, JsonValue]:
    before_entry = _entrypoints(diff.before)
    after_entry = _entrypoints(diff.after)
    before_python: list[JsonValue] = list(diff.before.python_dependencies)
    after_python: list[JsonValue] = list(diff.after.python_dependencies)
    added = list[JsonValue](sorted(diff.permissions_added))
    removed = list[JsonValue](sorted(diff.permissions_removed))
    changed: list[JsonValue] = [
        {
            "plugin_id": item.plugin_id,
            "from": {"version": item.before.text, "optional": False},
            "to": {"version": item.after.text, "optional": False},
        }
        for item in diff.requires_changed
    ]
    return {
        "permissions": {
            "added": added,
            "removed": removed,
        },
        "dependencies": {
            "added": [_requirement(item) for item in diff.requires_added],
            "removed": [_requirement(item) for item in diff.requires_removed],
            "changed": changed,
        },
        "entrypoints": {
            "from": before_entry,
            "to": after_entry,
            "changed": before_entry != after_entry,
        },
        "python_dependencies": {
            "from": before_python,
            "to": after_python,
            "changed": before_python != after_python,
        },
    }


def _installation(item: Installation, *, active: bool) -> dict[str, JsonValue]:
    return {
        "manifest": _manifest(item.manifest),
        "sha256": item.sha256,
        "path": str(item.package.root),
        "active": active,
    }


def _inventory_entry(entry: InventoryEntry) -> dict[str, JsonValue]:
    curated: dict[str, JsonValue] | None = None
    if entry.curated is not None:
        curated = {
            "manifest": _manifest(entry.curated.manifest),
            "sha256": entry.curated.sha256,
            "cached": entry.curated.cached,
            "diff": None if entry.curated.diff is None else _diff(entry.curated.diff),
        }
    cached: list[JsonValue] = [
        _installation(item, active=item == entry.active) for item in entry.cached
    ]
    return {
        "plugin_id": entry.plugin_id,
        "name": entry.name,
        "state": entry.state,
        "active": None if entry.active is None else _installation(entry.active, active=True),
        "cached_versions": cached,
        "curated": curated,
    }


def _installed(item: Installed) -> dict[str, JsonValue]:
    """The original install result; `path` is the immutable cached package."""
    return {
        "manifest": _manifest(item.installation.manifest),
        "sha256": item.installation.sha256,
        "path": str(item.installation.package.root),
    }


def _pointer(pointer: ActivePointer, *, data_root: Path) -> dict[str, JsonValue]:
    """The original activation pointer; the path is derived, as the stored pointer's is."""
    return {
        "plugin_id": pointer.plugin_id,
        "version": str(pointer.version),
        "sha256": pointer.sha256,
        "path": str(data_root / pointer.cached_path()),
        "order": pointer.order,
    }


def _environment(report: EnvironmentReport) -> dict[str, JsonValue]:
    return {
        "changed": report.changed,
        "fingerprint": report.fingerprint,
        "requirements": list(report.requirements),
    }


def _experience(experience: Experience) -> dict[str, JsonValue]:
    """The original `public_dict`: the stored document without `schema_version`."""
    plugins: list[JsonValue] = [
        {
            "id": item.plugin_id,
            "version": None if item.version is None else str(item.version),
            "config": dict(item.config),
        }
        for item in experience.plugins
    ]
    return {
        "id": experience.experience_id,
        "name": experience.name,
        "description": experience.description,
        "image": experience.image,
        "plugins": plugins,
    }


def _catalog(catalog: Catalog) -> dict[str, JsonValue]:
    """The original catalog document (schema version 1): one row per release, one per
    curated Experience; the Plugin Center reads release `id`, `version` and `name`."""
    plugins: list[JsonValue] = [
        {
            "id": release.manifest.plugin_id,
            "name": release.manifest.name,
            "version": str(release.manifest.version),
            "artifact": release.artifact,
            "sha256": release.sha256,
        }
        for release in catalog.releases
    ]
    experiences: list[JsonValue] = [
        {
            "id": bundled.experience.experience_id,
            "name": bundled.experience.name,
            "manifest": bundled.manifest,
            "image": bundled.experience.image,
        }
        for bundled in catalog.experiences
    ]
    return {"schema_version": 1, "plugins": plugins, "experiences": experiences}


# ---------------------------------------------------------------------------------------------
# Routes.


def register_plugin_routes(app: FastAPI, deps: AppDependencies) -> None:
    def platform() -> PluginPlatform:
        if deps.plugins is None:
            raise HTTPException(status_code=503, detail="Plugin platform is not available")
        return deps.plugins

    @app.get("/plugins")
    def get_plugins() -> dict[str, JsonValue]:
        current = platform()
        try:
            status = read_status(
                StatusInput(boot=current.boot, catalog_root=current.catalog_root),
                data_root=current.data_root,
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        loaded: list[JsonValue] = []
        settings: list[JsonValue] = []
        for plugin in status.loaded:
            manifest = plugin.package.manifest
            loaded.append(
                {
                    **_manifest(manifest),
                    "frontend_url": (
                        None
                        if manifest.frontend is None
                        else f"/plugins/assets/{manifest.plugin_id}/{manifest.frontend.entry}"
                    ),
                }
            )
            if manifest.settings:
                settings.append(
                    {"plugin_id": manifest.plugin_id, "value": {"fields": _settings(manifest)}}
                )
        disabled: dict[str, JsonValue] = {
            plugin_id: exclusion.message
            for plugin_id, exclusion in status.disabled_for_boot.items()
        }
        plugins: list[JsonValue] = [_inventory_entry(entry) for entry in status.inventory]
        return {
            "plugins": plugins,
            "loaded": loaded,
            "disabled_for_boot": disabled,
            # Providers, routers and panels are code (injections and frontend entries) in
            # Plugins 2, not runtime registrations; only settings remain declared data.
            "contributions": {"providers": [], "routes": [], "settings": settings, "panels": []},
            "commands": catalog_documents(),
        }

    @app.get("/plugins/events")
    def get_plugin_events(
        limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    ) -> list[JsonValue]:
        current = platform()
        read = read_events(ReadInput(plugin_id=None, limit=limit), data_root=current.data_root)
        return [
            {
                "ts": event.ts,
                "event": event.event,
                "plugin_id": event.plugin_id,
                "details": dict(event.details),
            }
            for event in read.events
        ]

    @app.post("/plugins/{plugin_id}/observe")
    async def observe_frontend_plugin(plugin_id: str, request: Request) -> dict[str, bool]:
        current = platform()
        document = await _json_body(request)
        try:
            await run_in_threadpool(
                observe, ObserveInput(plugin_id, document), data_root=current.data_root
            )
        except StoreError as error:
            raise _refused(error) from None
        return {"recorded": True}

    @app.get("/plugins/{plugin_id}/config")
    def get_plugin_config(plugin_id: str) -> dict[str, JsonValue]:
        current = platform()
        try:
            return read_config(plugin_id, spaces=current.spaces)
        except _REFUSALS as error:
            raise _refused(error) from None

    @app.put("/plugins/{plugin_id}/config")
    async def put_plugin_config(plugin_id: str, request: Request) -> dict[str, bool]:
        current = platform()
        document = await _json_body(request)
        try:
            await run_in_threadpool(
                write_config, ConfigInput(plugin_id, document), spaces=current.spaces
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        return {"saved": True}

    @app.post("/plugins/install")
    def install_plugin(body: PluginInstallBody) -> dict[str, JsonValue]:
        current = platform()
        try:
            installed = install_archive(
                Path(body.zip_path).expanduser().resolve(), data_root=current.data_root
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        return _installed(installed)

    async def receive_zip[T](request: Request, handler: Callable[[Path], T], prefix: str) -> T:
        """Stream an uploaded ZIP to a temporary file and hand it to `handler`."""
        with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
            path = Path(temporary) / "plugin.zip"
            size = 0
            with path.open("wb") as handle:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > _MAX_ZIP_BYTES:
                        raise HTTPException(status_code=422, detail="Plugin ZIP exceeds 100 MiB")
                    handle.write(chunk)
            if size == 0:
                raise HTTPException(status_code=422, detail="Plugin ZIP is empty")
            try:
                return await run_in_threadpool(handler, path)
            except _REFUSALS as error:
                raise _refused(error) from None

    @app.post("/plugins/install-upload")
    async def upload_plugin(request: Request) -> dict[str, JsonValue]:
        current = platform()

        def install(path: Path) -> dict[str, JsonValue]:
            return _installed(install_archive(path, data_root=current.data_root))

        return await receive_zip(request, install, "alex-tavern-upload-")

    @app.post("/plugins/inspect-upload")
    async def inspect_uploaded_plugin(request: Request) -> dict[str, JsonValue]:
        platform()

        def review(path: Path) -> dict[str, JsonValue]:
            inspected = inspect_archive(path)
            return {"manifest": _manifest(inspected.manifest), "sha256": inspected.sha256}

        return await receive_zip(request, review, "alex-tavern-inspect-")

    @app.get("/plugins/catalog")
    def get_plugin_catalog(refresh: bool = False) -> dict[str, JsonValue]:
        # The bundled catalog is always current: `refresh` (a remote hub resync in the
        # original) is accepted and changes nothing. Reading it materializes the curated
        # Experiences under the data root, as the original hub sync did.
        del refresh
        current = platform()
        try:
            sync_experiences(current.catalog_root, data_root=current.data_root)
            return _catalog(read_catalog(current.catalog_root))
        except _REFUSALS as error:
            raise _refused(error) from None

    @app.post("/plugins/catalog/{plugin_id}/install")
    def install_curated_plugin(plugin_id: str, version: str | None = None) -> dict[str, JsonValue]:
        current = platform()
        try:
            installed = install_curated(
                CuratedInput(
                    parse.plugin_id(plugin_id),
                    None if version is None else parse.version(version),
                    None,
                ),
                data_root=current.data_root,
                catalog_root=current.catalog_root,
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        return _installed(installed)

    @app.post("/plugins/catalog/{plugin_id}/update")
    def update_curated_plugin(plugin_id: str, body: PluginUpdateBody) -> dict[str, JsonValue]:
        current = platform()
        try:
            updated = update_curated(
                UpdateInput(
                    parse.plugin_id(plugin_id),
                    parse.version(body.version),
                    parse.sha256(body.sha256),
                ),
                data_root=current.data_root,
                catalog_root=current.catalog_root,
                spaces=current.spaces,
                environment=current.environment,
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        return {
            "installed": None if updated.installed is None else _installed(updated.installed),
            "activated": _pointer(updated.activated.pointer, data_root=current.data_root),
            "environment": _environment(updated.activated.applied.environment),
            "restart": True,
        }

    @app.post("/plugins/{plugin_id}/activate")
    def activate_plugin(plugin_id: str, body: PluginActivationBody) -> dict[str, JsonValue]:
        current = platform()
        try:
            activated = activate(
                ActivateInput(
                    parse.plugin_id(plugin_id),
                    None if body.version is None else parse.version(body.version),
                    None if body.sha256 is None else parse.sha256(body.sha256),
                ),
                data_root=current.data_root,
                spaces=current.spaces,
                environment=current.environment,
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        return {
            "activated": _pointer(activated.pointer, data_root=current.data_root),
            "environment": _environment(activated.applied.environment),
            "restart": True,
        }

    @app.post("/plugins/{plugin_id}/deactivate")
    def deactivate_plugin(plugin_id: str) -> dict[str, JsonValue]:
        current = platform()
        try:
            deactivated = deactivate(
                parse.plugin_id(plugin_id),
                data_root=current.data_root,
                spaces=current.spaces,
                environment=current.environment,
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        return {
            "deactivated": deactivated.changed,
            "environment": _environment(deactivated.applied.environment),
            "restart": deactivated.changed,
        }

    @app.delete("/plugins/{plugin_id}/installations/{version}/{sha256}")
    def uninstall_plugin(plugin_id: str, version: str, sha256: str) -> dict[str, JsonValue]:
        current = platform()
        in_use = frozenset(
            InstallationKey(item.pointer.plugin_id, item.pointer.version, item.pointer.sha256)
            for item in current.boot.loaded
        )
        try:
            removed = uninstall(
                UninstallInput(
                    parse.plugin_id(plugin_id),
                    parse.version(version),
                    parse.sha256(sha256),
                    in_use,
                ),
                data_root=current.data_root,
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        # Active and loaded packages are refused rather than deactivated on the way out, so
        # nothing about the next boot changes: no environment rebuild, no restart.
        return {
            "uninstalled": {
                "plugin_id": removed.plugin_id,
                "version": str(removed.version),
                "sha256": removed.sha256,
                "deactivated": False,
            },
            "environment": None,
            "restart": False,
        }

    @app.post("/plugins/restart")
    def restart_plugins(background_tasks: BackgroundTasks) -> dict[str, bool]:
        """Apply the persisted active set by replacing the supervised server process."""
        background_tasks.add_task(platform().restart.request_restart)
        return {"restart": True}

    @app.get("/plugins/assets/{plugin_id}/{relative_path:path}")
    def get_plugin_asset(plugin_id: str, relative_path: str) -> FileResponse:
        path = plugin_asset(AssetInput(plugin_id, relative_path), loaded=platform().boot.loaded)
        if path is None:
            raise HTTPException(status_code=404, detail="Plugin asset not found")
        return FileResponse(path)

    @app.get("/experiences")
    def get_experiences() -> list[JsonValue]:
        return [_experience(item) for item in list_experiences(platform().data_root)]

    @app.get("/experiences/assets/{relative_path:path}")
    def get_experience_asset(relative_path: str) -> FileResponse:
        path = experience_asset(relative_path, data_root=platform().data_root)
        if path is None:
            raise HTTPException(status_code=404, detail="Experience asset not found")
        return FileResponse(path)

    @app.put("/experiences/{experience_id}")
    async def put_experience(experience_id: str, request: Request) -> dict[str, JsonValue]:
        current = platform()
        document = await _json_body(request)
        try:
            saved = await run_in_threadpool(
                save_experience, SaveInput(experience_id, document), data_root=current.data_root
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        return _experience(saved)

    @app.post("/experiences/{experience_id}/activate")
    def activate_experience_route(experience_id: str) -> dict[str, JsonValue]:
        current = platform()
        parsed = parse_experience_id(experience_id)
        if parsed is None:
            raise HTTPException(status_code=422, detail=f"Invalid Experience id: {experience_id!r}")
        try:
            activation = activate_experience(
                ExperienceInput(parsed),
                data_root=current.data_root,
                catalog_root=current.catalog_root,
                spaces=current.spaces,
                environment=current.environment,
            )
        except _REFUSALS as error:
            raise _refused(error) from None
        installed: list[JsonValue] = [_installed(item) for item in activation.installed]
        activated: list[JsonValue] = [
            _pointer(pointer, data_root=current.data_root) for pointer in activation.applied.written
        ]
        return {
            "experience": _experience(activation.experience),
            "installed": installed,
            "activated": activated,
            "restart": True,
            "environment": _environment(activation.applied.environment),
        }
