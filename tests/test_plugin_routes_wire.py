"""Plugin, catalog and Experience routes over the real application (`open_app`), with a
temporary data root, a fixture bundled catalog, a fake wheel installer and a fake restart.

The asserted wire is the original's (`src/main.py` 1146-1370), which the unchanged Plugin
Center (`plugin-center.js`), plugin runtime and API module read.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI
from test_http_parity_and_server import _fetch_token, _unused_model_transport
from test_plugin_lifecycle_fakes import (
    FakeRestart,
    FakeWheels,
    Source,
    archive,
    catalog,
    experience,
    pointer,
    spaces,
)

from backend_frontend.http.server import ServerRestart, open_app
from backend_logic.plugins.boot.contracts import BootReport, LoadedPlugin, unbooted
from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.store.install.run import run as install

ALPHA = PluginId("dev.tests.alpha")
THEME = PluginId("dev.tests.theme")


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(_unused_model_transport))


@dataclass
class Served:
    api: httpx.AsyncClient
    headers: dict[str, str]
    data_root: Path
    wheels: FakeWheels
    restart: FakeRestart


@asynccontextmanager
async def _serve(
    tmp_path: Path, *, catalog_root: Path, boot: BootReport | None = None
) -> AsyncIterator[Served]:
    data_root = tmp_path / "data"
    data_root.mkdir(exist_ok=True)
    wheels = FakeWheels()
    restart = FakeRestart()
    async with (
        open_app(
            data_root=data_root,
            client_factory=_client,
            boot=boot,
            spaces=spaces(data_root),
            catalog_root=catalog_root,
            environment=wheels,
            restart=restart,
        ) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as api,
    ):
        headers = {"X-Tavern-Token": await _fetch_token(api)}
        yield Served(api, headers, data_root, wheels, restart)


def _catalog(tmp_path: Path) -> Path:
    return catalog(
        tmp_path / "catalog",
        [
            Source(
                ALPHA,
                "alpha",
                "1.1.0",
                name="Alpha",
                permissions=("model.call",),
                python=("alpha-lib==2",),
            ),
            Source(THEME, "theme", "1.0.0", name="Theme", backend=False, frontend=True),
        ],
        [experience("styled", [(THEME, None, {"accent": "cream"})])],
    )


async def test_status_catalog_and_lifecycle_wire(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    old_zip, old_sha = archive(Source(ALPHA, "alpha", "1.0.0", name="Alpha"), scratch)
    async with _serve(tmp_path, catalog_root=_catalog(tmp_path)) as served:
        api, headers = served.api, served.headers

        empty = (await api.get("/plugins")).json()
        assert set(empty) == {
            "plugins",
            "loaded",
            "disabled_for_boot",
            "contributions",
            "commands",
        }
        assert {item["plugin_id"]: item["state"] for item in empty["plugins"]} == {
            ALPHA: "not_installed",
            THEME: "not_installed",
        }
        assert empty["contributions"] == {
            "providers": [],
            "routes": [],
            "settings": [],
            "panels": [],
        }

        installed = await api.post(
            "/plugins/install", json={"zip_path": str(old_zip)}, headers=headers
        )
        assert installed.status_code == 200, installed.text
        body = installed.json()
        assert set(body) == {"manifest", "sha256", "path"} and body["sha256"] == old_sha
        manifest = body["manifest"]
        assert manifest["plugin_id"] == ALPHA and manifest["version"] == "1.0.0"
        assert manifest["entrypoints"] == {
            "backend": ["add backend_logic.extensions.alpha"],
            "frontend": None,
        }
        assert manifest["dependencies"] == [] and manifest["python_dependencies"] == []

        activated = await api.post(f"/plugins/{ALPHA}/activate", json={}, headers=headers)
        assert activated.status_code == 200, activated.text
        assert activated.json() == {
            "activated": {
                "plugin_id": ALPHA,
                "version": "1.0.0",
                "sha256": old_sha,
                "path": str(served.data_root / "plugins" / "cached" / ALPHA / "1.0.0" / old_sha),
                "order": 0,
            },
            # The first build publishes the (empty) environment directory: `changed`.
            "environment": {
                "changed": True,
                "fingerprint": activated.json()["environment"]["fingerprint"],
                "requirements": [],
            },
            "restart": True,
        }
        # No wheels requested: the fake installer was never called.
        assert served.wheels.calls == []

        status = (await api.get("/plugins")).json()
        alpha = next(item for item in status["plugins"] if item["plugin_id"] == ALPHA)
        assert alpha["state"] == "update_available" and alpha["name"] == "Alpha"
        assert alpha["active"]["sha256"] == old_sha and alpha["active"]["active"] is True
        assert [item["active"] for item in alpha["cached_versions"]] == [True]
        diff = alpha["curated"]["diff"]
        assert diff["permissions"] == {"added": ["model.call"], "removed": []}
        assert diff["python_dependencies"] == {
            "from": [],
            "to": ["alpha-lib==2"],
            "changed": True,
        }
        assert diff["entrypoints"]["changed"] is False
        assert diff["dependencies"] == {"added": [], "removed": [], "changed": []}
        # Activated after boot: persisted for the next process, not loaded by this one.
        assert status["loaded"] == []

        catalog_body = (await api.get("/plugins/catalog")).json()
        assert catalog_body["schema_version"] == 1
        assert {
            (item["id"], item["version"], item["name"]) for item in catalog_body["plugins"]
        } == {
            (ALPHA, "1.1.0", "Alpha"),
            (THEME, "1.0.0", "Theme"),
        }
        assert [item["id"] for item in catalog_body["experiences"]] == ["styled"]

        refused = await api.post(
            f"/plugins/catalog/{ALPHA}/update",
            json={"version": "1.1.0", "sha256": "f" * 64},
            headers=headers,
        )
        assert refused.status_code == 422
        assert "bundled catalog" in refused.json()["detail"]
        updated = await api.post(
            f"/plugins/catalog/{ALPHA}/update",
            json={"version": "1.1.0", "sha256": alpha["curated"]["sha256"]},
            headers=headers,
        )
        assert updated.status_code == 200, updated.text
        update_body = updated.json()
        assert set(update_body) == {"installed", "activated", "environment", "restart"}
        assert update_body["activated"]["version"] == "1.1.0" and update_body["restart"] is True
        assert update_body["environment"]["requirements"] == ["alpha-lib==2"]
        assert served.wheels.calls == [("alpha-lib==2",)]

        # The old release is no longer active: it can be removed without a restart.
        removed = await api.delete(
            f"/plugins/{ALPHA}/installations/1.0.0/{old_sha}", headers=headers
        )
        assert removed.status_code == 200, removed.text
        assert removed.json() == {
            "uninstalled": {
                "plugin_id": ALPHA,
                "version": "1.0.0",
                "sha256": old_sha,
                "deactivated": False,
            },
            "environment": None,
            "restart": False,
        }
        active_sha = update_body["activated"]["sha256"]
        still_active = await api.delete(
            f"/plugins/{ALPHA}/installations/1.1.0/{active_sha}", headers=headers
        )
        assert still_active.status_code == 422 and "is active" in still_active.json()["detail"]

        deactivated = await api.post(f"/plugins/{ALPHA}/deactivate", headers=headers)
        assert deactivated.json()["deactivated"] is True
        assert deactivated.json()["restart"] is True
        assert pointer(served.data_root, ALPHA) is None
        idle = await api.post(f"/plugins/{ALPHA}/deactivate", headers=headers)
        assert (idle.json()["deactivated"], idle.json()["restart"]) == (False, False)

        curated = await api.post(f"/plugins/catalog/{THEME}/install", headers=headers)
        assert curated.status_code == 200 and curated.json()["manifest"]["plugin_id"] == THEME
        unknown = await api.post("/plugins/catalog/dev.tests.unknown/install", headers=headers)
        assert unknown.status_code == 422

        events = (await api.get("/plugins/events", params={"limit": 50})).json()
        assert isinstance(events, list) and events
        assert set(events[0]) == {"ts", "event", "plugin_id", "details"}
        assert "installed" in {item["event"] for item in events}
        assert (await api.get("/plugins/events", params={"limit": 0})).status_code == 422


async def test_requests_are_parsed_at_ingestion_and_refusals_answer_422(
    tmp_path: Path,
) -> None:
    async with _serve(tmp_path, catalog_root=_catalog(tmp_path)) as served:
        api, headers = served.api, served.headers
        for path, body in (
            ("/plugins/Not An Id/activate", {}),
            (f"/plugins/{ALPHA}/activate", {"version": "one"}),
            (f"/plugins/{ALPHA}/activate", {"sha256": "XYZ"}),
            (f"/plugins/{ALPHA}/activate", {}),
            ("/plugins/install", {"zip_path": str(tmp_path / "missing.zip")}),
        ):
            response = await api.post(path, json=body, headers=headers)
            assert response.status_code == 422, (path, body, response.text)
            assert isinstance(response.json()["detail"], str)
        assert not (served.data_root / "plugins" / "started").exists()

        # Unsafe methods keep the platform's token check.
        unauthorized = await api.post(f"/plugins/{ALPHA}/activate", json={})
        assert unauthorized.status_code in (401, 403)


async def test_uploads_config_observe_and_restart(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    zip_path, sha256 = archive(Source(ALPHA, "alpha", "1.0.0"), scratch)
    async with _serve(tmp_path, catalog_root=tmp_path / "no-catalog") as served:
        api, headers = served.api, served.headers

        inspected = await api.post(
            "/plugins/inspect-upload", content=zip_path.read_bytes(), headers=headers
        )
        assert inspected.status_code == 200
        assert set(inspected.json()) == {"manifest", "sha256"}
        assert inspected.json()["sha256"] == sha256
        assert not (served.data_root / "plugins" / "cached").exists()

        uploaded = await api.post(
            "/plugins/install-upload", content=zip_path.read_bytes(), headers=headers
        )
        assert uploaded.status_code == 200
        assert uploaded.json()["sha256"] == sha256
        assert (served.data_root / "plugins" / "cached" / ALPHA / "1.0.0" / sha256).is_dir()

        empty = await api.post("/plugins/install-upload", content=b"", headers=headers)
        assert (empty.status_code, empty.json()) == (422, {"detail": "Plugin ZIP is empty"})
        garbage = await api.post("/plugins/inspect-upload", content=b"garbage", headers=headers)
        assert garbage.status_code == 422

        assert (await api.get(f"/plugins/{ALPHA}/config")).json() == {}
        saved = await api.put(
            f"/plugins/{ALPHA}/config", json={"enabled": True, "level": 2}, headers=headers
        )
        assert saved.json() == {"saved": True}
        assert (await api.get(f"/plugins/{ALPHA}/config")).json() == {"enabled": True, "level": 2}
        not_object = await api.put(f"/plugins/{ALPHA}/config", json=[1], headers=headers)
        assert not_object.status_code == 422

        observed = await api.post(
            f"/plugins/{ALPHA}/observe",
            json={"permission": "frontend.dom.mount", "slot": "session.tools", "api_key": "x"},
            headers=headers,
        )
        assert observed.json() == {"recorded": True}
        events = (await api.get("/plugins/events")).json()
        access = [item for item in events if item["event"] == "permission_access"]
        assert access[-1]["plugin_id"] == ALPHA
        assert access[-1]["details"]["permission"] == "frontend.dom.mount"
        assert access[-1]["details"]["slot"] == "session.tools"
        # The journal redacts secret-shaped keys.
        assert access[-1]["details"]["api_key"] != "x"

        assert served.restart.requests == 0
        restarted = await api.post("/plugins/restart", headers=headers)
        assert restarted.json() == {"restart": True}
        # The background task runs after the response is sent.
        assert served.restart.requests == 1


async def test_loaded_plugins_frontend_assets_and_boot_exclusions(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    data_root = tmp_path / "data"
    data_root.mkdir()
    source = Source(
        THEME,
        "theme",
        "1.0.0",
        name="Theme",
        backend=False,
        frontend=True,
        settings=({"key": "dark", "type": "boolean", "label": {"en": "Dark"}, "default": False},),
    )
    installed = install(archive(source, scratch)[0], data_root=data_root).installation
    boot = replace(
        unbooted(tmp_path),
        loaded=(
            LoadedPlugin(
                pointer=ActivePointer(THEME, installed.manifest.version, installed.sha256, 0),
                package=installed.package,
            ),
        ),
        disabled_for_boot={
            PluginId("dev.tests.broken"): Exclusion("missing_requirement", "requires scope")
        },
    )
    async with _serve(tmp_path, catalog_root=tmp_path / "no-catalog", boot=boot) as served:
        api, headers = served.api, served.headers
        status = (await api.get("/plugins")).json()
        assert [item["plugin_id"] for item in status["loaded"]] == [THEME]
        assert status["loaded"][0]["frontend_url"] == f"/plugins/assets/{THEME}/frontend/index.js"
        assert status["loaded"][0]["version"] == "1.0.0"
        assert status["disabled_for_boot"] == {"dev.tests.broken": "requires scope"}
        assert status["contributions"]["settings"] == [
            {
                "plugin_id": THEME,
                "value": {
                    "fields": [
                        {
                            "key": "dark",
                            "type": "boolean",
                            "label": {"en": "Dark"},
                            "default": False,
                        }
                    ]
                },
            }
        ]

        served_entry = await api.get(status["loaded"][0]["frontend_url"])
        assert served_entry.status_code == 200
        assert "export function activate" in served_entry.text
        for missing in (
            f"/plugins/assets/{THEME}/plugin.json",
            f"/plugins/assets/{THEME}/frontend/missing.js",
            f"/plugins/assets/{THEME}/frontend/../plugin.json",
            f"/plugins/assets/{ALPHA}/frontend/index.js",
        ):
            assert (await api.get(missing)).status_code == 404, missing

        # A package the running process loaded is refused for removal until restart.
        loaded_removal = await api.delete(
            f"/plugins/{THEME}/installations/1.0.0/{installed.sha256}", headers=headers
        )
        assert loaded_removal.status_code == 422


async def test_experience_routes(tmp_path: Path) -> None:
    async with _serve(tmp_path, catalog_root=_catalog(tmp_path)) as served:
        api, headers = served.api, served.headers
        # Reading the catalog materializes curated Experiences, as the original hub sync did.
        await api.get("/plugins/catalog")
        listed = (await api.get("/experiences")).json()
        assert listed == [
            {
                "id": "styled",
                "name": "Styled",
                "description": "A curated set",
                "image": "/experiences/assets/card.svg",
                "plugins": [{"id": THEME, "version": None, "config": {"accent": "cream"}}],
            }
        ]
        image = await api.get(listed[0]["image"])
        assert image.status_code == 200 and image.content == b"<svg/>"
        assert (await api.get("/experiences/assets/../plugins/events.jsonl")).status_code == 404

        mismatch = await api.put("/experiences/other", json=experience("mine", []), headers=headers)
        assert (mismatch.status_code, mismatch.json()) == (
            422,
            {"detail": "Path and Experience id must match"},
        )
        own = experience("mine", [(ALPHA, "1.1.0", {})])
        saved = await api.put("/experiences/mine", json=own, headers=headers)
        assert saved.status_code == 200
        assert saved.json()["id"] == "mine" and "schema_version" not in saved.json()

        activated = await api.post("/experiences/styled/activate", headers=headers)
        assert activated.status_code == 200, activated.text
        body = activated.json()
        assert set(body) == {"experience", "installed", "activated", "restart", "environment"}
        assert body["restart"] is True
        assert [item["manifest"]["plugin_id"] for item in body["installed"]] == [THEME]
        assert [(item["plugin_id"], item["order"]) for item in body["activated"]] == [(THEME, 0)]
        assert pointer(served.data_root, THEME) is not None
        assert (await api.get(f"/plugins/{THEME}/config")).json() == {"accent": "cream"}

        unknown = await api.post("/experiences/nowhere/activate", headers=headers)
        assert unknown.status_code == 422
        invalid = await api.post("/experiences/Not Valid/activate", headers=headers)
        assert invalid.status_code == 422


async def test_first_start_activates_the_bundled_default_experience(tmp_path: Path) -> None:
    catalog_root = catalog(
        tmp_path / "catalog",
        [Source(THEME, "theme", "1.0.0", backend=False, frontend=True)],
        [experience("before_the_war", [(THEME, None, {})])],
    )
    async with _serve(tmp_path, catalog_root=catalog_root) as served:
        stored = pointer(served.data_root, THEME)
        assert isinstance(stored, dict) and stored["order"] == 0
        assert (served.data_root / "plugins" / "bootstrap.json").is_file()
        # Persisted for the next boot; this process booted before the activation.
        assert (await served.api.get("/plugins")).json()["loaded"] == []


def test_server_restart_stops_serving_and_reports_the_request() -> None:
    server = uvicorn.Server(uvicorn.Config(FastAPI()))
    restart = ServerRestart()
    restart.attach(server)
    assert not restart.requested and not server.should_exit
    restart.request_restart()
    # `main` turns `requested` into the supervisor's restart exit code after serving ends.
    assert restart.requested and server.should_exit
