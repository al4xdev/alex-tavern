"""Namespaced HTTP ownership and async plugin cleanup contracts."""

from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from starlette.staticfiles import StaticFiles

from src.plugins.manifest import load_manifest
from src.plugins.runtime import PluginRuntime


@pytest.mark.parametrize(
    "path",
    [
        "//evil",
        "/../config",
        "/%2e%2e/config",
        "/config",
        "/observe",
        "/assets/x",
        "/x?url=https://evil",
        "/x\\y",
    ],
)
def test_router_rejects_namespace_escape(path: str) -> None:
    runtime = PluginRuntime()
    router = APIRouter()
    router.add_api_route(path, lambda: {})
    with pytest.raises(ValueError):
        runtime.register_router("test", router)


@pytest.mark.asyncio
async def test_router_mount_precedes_static_and_shutdown_removes_only_owned(tmp_path: Path) -> None:
    app = FastAPI()
    app.mount("/", StaticFiles(directory=tmp_path))
    original = list(app.routes)
    for _ in range(2):
        runtime = PluginRuntime()
        router = APIRouter()
        router.add_api_route("/oauth/start", lambda: {"ok": True}, methods=["POST"])
        runtime.register_router("test", router)
        runtime.mount_routers(app)
        with TestClient(app) as client:
            assert client.post("/plugins/test/oauth/start").json() == {"ok": True}
        assert len(app.routes) == len(original) + 1
        assert runtime.public_status()["contributions"]["routes"] == []
        await runtime.shutdown()
        assert app.routes == original


@pytest.mark.asyncio
async def test_failed_setup_cleanup_and_reverse_order() -> None:
    runtime = PluginRuntime()
    calls = []

    async def first() -> None:
        calls.append("first")

    async def failed() -> None:
        calls.append("failed")
        raise RuntimeError("private credential")

    async def last() -> None:
        calls.append("last")

    runtime.on_shutdown("healthy", first)
    runtime.on_shutdown("broken", failed)
    runtime.on_shutdown("healthy", last)
    runtime.disable_for_boot("broken", "setup failed")
    await runtime.cleanup_failed_setups()
    assert calls == ["failed"]
    await runtime.shutdown()
    assert calls == ["failed", "last", "first"]
    await runtime.shutdown()
    assert calls == ["failed", "last", "first"]


@pytest.mark.asyncio
async def test_actual_setup_failure_retains_cleanup_but_discards_router(tmp_path: Path) -> None:
    package = tmp_path / "broken"
    package.mkdir()
    (package / "plugin.toml").write_text("""schema_version = 1
id = "test.broken"
name = "Broken fixture"
version = "1.0.0"
description = "Lifecycle regression"
license = "MIT"
authors = ["Tests"]
permissions = []
dependencies = []
[entrypoints]
backend = "backend.py"
[order]
priority = 0
before = []
after = []
[python]
dependencies = []
""")
    marker = tmp_path / "cleaned"
    (package / "backend.py").write_text(f"""from fastapi import APIRouter
from pathlib import Path
from src.llm.adapters.deepseek import DeepSeekAdapter
from src.llm.adapters.registry import register_provider_adapter
class Adapter(DeepSeekAdapter):
    name = "test-broken-provider"
async def cleanup():
    Path({str(marker)!r}).write_text("cleaned")
def setup(context):
    register_provider_adapter(Adapter())
    context.on_shutdown(cleanup)
    router = APIRouter()
    router.add_api_route("/oauth/start", lambda: {{}})
    context.register_router(router)
    raise RuntimeError("setup failed")
""")
    runtime = PluginRuntime()
    runtime._load(load_manifest(package), package)
    assert "test.broken" in runtime.disabled_for_boot
    from src.llm.adapters.registry import provider_names

    assert "test-broken-provider" not in provider_names()
    assert not marker.exists()
    await runtime.cleanup_failed_setups()
    assert marker.read_text() == "cleaned"
    app = FastAPI()
    original = list(app.routes)
    runtime.mount_routers(app)
    assert app.routes == original
    await runtime.shutdown()


def test_main_lifetimes_and_security(monkeypatch: pytest.MonkeyPatch) -> None:
    from src import main

    monkeypatch.setattr(main, "prepare_runtime_experience", lambda: None)
    cleanups = []

    def boot(runtime: PluginRuntime) -> None:
        router = APIRouter()
        router.add_api_route("/oauth/start", lambda: {"ok": True}, methods=["POST"])
        runtime.register_router("test", router)

        async def cleanup() -> None:
            cleanups.append("done")

        runtime.on_shutdown("test", cleanup)

    monkeypatch.setattr(PluginRuntime, "boot", boot)
    original = list(main.app.routes)
    for _ in range(2):
        with TestClient(main.app) as client:
            assert client.post("/plugins/test/oauth/start").status_code == 403
            headers = {"X-Tavern-Token": main.ACCESS_TOKEN}
            assert client.post("/plugins/test/oauth/start", headers=headers).json() == {"ok": True}
            headers["Origin"] = "https://attacker.example"
            assert client.post("/plugins/test/oauth/start", headers=headers).status_code == 403
        assert main.app.routes == original
    assert cleanups == ["done", "done"]


def test_startup_failure_runs_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    from src import main

    monkeypatch.setattr(main, "prepare_runtime_experience", lambda: None)
    calls = []

    def boot(runtime: PluginRuntime) -> None:
        async def cleanup() -> None:
            calls.append("done")

        runtime.on_shutdown("test", cleanup)

    def fail_config():  # noqa: ANN202
        raise RuntimeError("invalid config")

    monkeypatch.setattr(PluginRuntime, "boot", boot)
    monkeypatch.setattr(main, "prepare_runtime_config", fail_config)
    with pytest.raises(RuntimeError, match="invalid config"), TestClient(main.app):
        pass
    assert calls == ["done"]


def test_plugin_provider_config_loads_after_boot_on_repeated_lifetimes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from src import main
    from src.config import load_config
    from src.llm.adapters.deepseek import DeepSeekAdapter
    from src.llm.adapters.registry import provider_names, register_provider_adapter

    class PluginAdapter(DeepSeekAdapter):
        name = "test-provider"
        requires_secret_when_active = False

    path = tmp_path / "config.json"
    monkeypatch.setattr(main, "prepare_runtime_experience", lambda: None)
    monkeypatch.setattr(main, "prepare_runtime_config", lambda: load_config(path))
    monkeypatch.setattr(
        PluginRuntime, "boot", lambda runtime: register_provider_adapter(PluginAdapter())
    )
    assert "test-provider" not in provider_names()
    with TestClient(main.app):
        stored = main.app.state.runtime.stored_config
        assert "test-provider" in stored["providers"]
        stored["active_provider"] = "test-provider"
        path.write_text(json.dumps(stored))
    assert "test-provider" not in provider_names()
    with TestClient(main.app):
        assert main.app.state.runtime.stored_config["active_provider"] == "test-provider"
        assert main.app.state.runtime.server_config["provider"] == "test-provider"
    assert "test-provider" not in provider_names()
