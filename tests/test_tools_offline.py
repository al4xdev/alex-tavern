"""Cache probe, plugin hub and app-mode guards: real runtime pieces, fake HTTP only."""

import json
from pathlib import Path

import httpx
import plugin_hub
import prompt_cache_probe
import pytest
from playtest_harness import prepare_output_dir
from playtest_http import HTTPRunner, PlaytestConfigurationError, validate_app_url
from tool_evidence import SessionFiles, read_journal
from tools_fakes import asgi_client, fake_app

from backend_logic.sessions.state.contracts import SessionId


def _cache_server() -> httpx.AsyncClient:
    """llama.cpp double: /props plus chat completions whose cache hit depends on the prefix."""

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/props"):
            return httpx.Response(200, json={"build_info": "b1", "model_alias": "/m/x.gguf"})
        body = json.loads(request.content.decode())
        system = body["messages"][0]["content"]
        cached = 0 if system.startswith("NEGATIVE") else 900
        usage = {
            "prompt_tokens": 1000,
            "completion_tokens": 1,
            "prompt_tokens_details": {"cached_tokens": cached},
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "OK"}}], "usage": usage}
        )

    return httpx.AsyncClient(transport=httpx.MockTransport(reply))


async def test_cache_probe_uses_the_model_call_and_journal(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    result = await prompt_cache_probe.run_probe(
        "llama_cpp", data_root, 2, 0.0, client_factory=_cache_server
    )
    assert result["verified"] is True
    assert result["best_repeated_hit_tokens"] == 900 and result["negative_hit_tokens"] == 0
    calls = result["calls"]
    assert isinstance(calls, list)
    assert [call["phase"] for call in calls if isinstance(call, dict)] == [
        "warm",
        "repeat-1",
        "repeat-2",
        "negative",
    ]
    server = result["server"]
    assert isinstance(server, dict) and server["model_alias"] == "x.gguf"
    session_id = str(result["session_id"])
    assert session_id.startswith("cache-probe-llama_cpp-")
    lines = await read_journal(SessionFiles(data_root, SessionId(session_id)))
    assert len(lines) == 12  # pre_credentials, pre_dispatch, post_dispatch per call


async def test_cache_probe_never_switches_provider(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    with pytest.raises(prompt_cache_probe.ProbeError, match="never switches"):
        await prompt_cache_probe.run_probe(
            "deepseek", data_root, 1, 0.0, client_factory=_cache_server
        )


THEME = "dev.alex-tavern.theme-creme"


def test_plugin_hub_syncs_and_installs_bundled_releases(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_root = tmp_path / "data"
    assert plugin_hub.main(["--data-root", str(data_root), "sync"]) == 0
    synced = json.loads(capsys.readouterr().out)
    assert synced["experiences"]
    for experience in synced["experiences"]:
        assert (data_root / "experiences" / f"{experience}.json").exists()
    assert plugin_hub.main(["--data-root", str(data_root), "install", THEME]) == 0
    installed = json.loads(capsys.readouterr().out)
    assert installed["plugin_id"] == THEME and installed["created"] is True
    assert Path(installed["path"]).is_relative_to(data_root)
    assert plugin_hub.main(["--data-root", str(data_root), "install", THEME]) == 0
    assert json.loads(capsys.readouterr().out)["created"] is False
    assert plugin_hub.main(["--data-root", str(data_root), "install", "Bad Id"]) == 1


async def test_app_mode_never_switches_or_reaches_foreign_sessions(tmp_path: Path) -> None:
    async with fake_app(tmp_path / "data") as app, asgi_client(app) as client:
        runner = HTTPRunner(client, "http://app.invalid", prepare_output_dir(tmp_path / "out"))
        with pytest.raises(PlaytestConfigurationError, match="not the app's active provider"):
            await runner.initialize("grok_supergrok")
        config = await runner.initialize("llama_cpp")
        assert config.provider == "llama_cpp"
        written = json.loads((tmp_path / "out" / "app-config.json").read_text(encoding="utf-8"))
        assert set(written) == {"provider", "model", "api_base"}
        with pytest.raises(PlaytestConfigurationError, match="only access sessions"):
            await runner.get_state("someone-else")
    for url in ("ftp://x", "http://user:pw@x", "http://x/?q=1"):
        with pytest.raises(PlaytestConfigurationError):
            validate_app_url(url)
