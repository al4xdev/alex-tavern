"""Bounded replay concurrency, cancellation and infrastructure failure cases."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from src.llm import replay
from src.store.locks import session_lock
from tests.test_owner_replay import FakeProcess, envelope
from tests.test_owner_replay import source as replay_source
from tools.replay_call import _parse_args

source = replay_source


@pytest.mark.asyncio
async def test_draws_are_concurrent_and_failures_finish_logging(source: Any) -> None:
    arrived = 0
    ready = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal arrived
        index = arrived
        arrived += 1
        if arrived == 4:
            ready.set()
        await ready.wait()
        return httpx.Response(200, json=envelope("bad-json" if index == 0 else '{"ok":true}'))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runtime = SimpleNamespace(server_config=source.config, llm_client=client)
        async with asyncio.timeout(2):
            with pytest.raises(ValueError, match="Replay provider call failed"):
                await replay.replay_recorded_call(
                    runtime, "source", replay.ReplayCallRequest(agent="narrator", runs=4)
                )
    logs = [json.loads(line) for line in source.path.read_text().splitlines()][1:]
    assert len(logs) == 4
    assert len({entry["operation_id"] for entry in logs}) == 4
    assert sum(entry["error"] is not None for entry in logs) == 1
    assert not session_lock("source").locked()


@pytest.mark.asyncio
async def test_replays_share_session_lock(source: Any) -> None:
    first_entered = asyncio.Event()
    release = asyncio.Event()
    dispatches = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal dispatches
        dispatches += 1
        first_entered.set()
        await release.wait()
        return httpx.Response(200, json=envelope())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runtime = SimpleNamespace(server_config=source.config, llm_client=client)
        first = asyncio.create_task(
            replay.replay_recorded_call(
                runtime, "source", replay.ReplayCallRequest(agent="narrator")
            )
        )
        await first_entered.wait()
        second = asyncio.create_task(
            replay.replay_recorded_call(
                runtime, "source", replay.ReplayCallRequest(agent="narrator")
            )
        )
        assert dispatches == 1
        release.set()
        await asyncio.gather(first, second)
    logs = [json.loads(line) for line in source.path.read_text().splitlines()][1:]
    assert dispatches == 2
    assert logs[0]["operation_id"] != logs[1]["operation_id"]


@pytest.mark.asyncio
async def test_endpoint_and_truncated_source_fail_before_credentials(
    source: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    source.record["request"]["provider_options"]["api_base"] = "https://old.deepseek.com"
    source.path.write_text(json.dumps(source.record) + "\n")
    async with httpx.AsyncClient() as client:
        runtime = SimpleNamespace(server_config=source.config, llm_client=client)
        with pytest.raises(ValueError, match="endpoint"):
            await replay.replay_recorded_call(
                runtime, "source", replay.ReplayCallRequest(agent="narrator")
            )
        monkeypatch.setattr(
            replay,
            "read_entries_page",
            lambda *args: {
                "entries": [],
                "next_offset": 1000,
            },
        )
        with pytest.raises(ValueError, match="1000"):
            await replay.replay_recorded_call(
                runtime, "source", replay.ReplayCallRequest(agent="narrator")
            )
    assert not source.adapter.resolutions


@pytest.mark.asyncio
async def test_curl_timeout_bounds_stdin_drain(monkeypatch: pytest.MonkeyPatch) -> None:
    process = FakeProcess(b"\n200", block=True)

    async def spawn(*args: Any, **kwargs: Any) -> FakeProcess:
        return process

    original = asyncio.timeout
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(asyncio, "timeout", lambda _: original(0.01))
    with pytest.raises(TimeoutError):
        await replay.curl_transport("https://api.deepseek.com/chat/completions", {}, {}, 1)
    assert process.killed


@pytest.mark.asyncio
async def test_curl_header_injection_and_diagnostic_redaction(
    source: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="header"):
        await replay.curl_transport(
            "https://api.deepseek.com/chat/completions",
            {},
            {"Authorization": "Bearer x\nverbose"},
            1,
        )
    process = FakeProcess(b"old-access refresh-secret\n500", b"old-access", code=1)

    async def spawn(*args: Any, **kwargs: Any) -> FakeProcess:
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    async with httpx.AsyncClient() as client:
        with pytest.raises(ValueError, match="Curl provider transport failed") as error:
            await replay.replay_recorded_call(
                SimpleNamespace(server_config=source.config, llm_client=client),
                "source",
                replay.ReplayCallRequest(agent="narrator", transport="curl"),
            )
    assert "old-access" not in str(error.value)
    assert "refresh-secret" not in source.path.read_text()


@pytest.mark.parametrize(
    "args",
    [
        ["--execute", "--runs", "0"],
        ["--execute", "--transport", "shell"],
        ["--extract-only", "--runs", "2"],
        [],
    ],
)
def test_cli_requires_explicit_mode_and_valid_factors(args: list[str]) -> None:
    with pytest.raises(SystemExit):
        _parse_args(["--session-id", "source", "--agent", "narrator", *args])
