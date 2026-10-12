"""Replay mechanics only: temporary evidence, mock HTTP and mock subprocess."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from src.llm import debug_log, replay
from src.llm.adapters.base import PreparedRequest, ResolvedCredentials
from src.llm.adapters.deepseek import DeepSeekAdapter
from src.llm.adapters.registry import (
    provider_adapters,
    register_provider_adapter,
    restore_provider_adapters,
)
from src.llm.client import chat_completion
from src.store.locks import session_lock
from src.store.sessions import SessionNotFoundError
from tools.mcp_server import DebugApiClient, create_mcp_server
from tools.replay_call import _parse_args, run

SCHEMA = {
    "name": "fixture",
    "schema": {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
        "additionalProperties": False,
    },
}


class FakeAdapter(DeepSeekAdapter):
    name = "fake_replay"

    def __init__(self) -> None:
        self.preparations = 0
        self.resolutions: list[Any] = []

    def prepare_request(self, *args: Any, **kwargs: Any) -> PreparedRequest:
        self.preparations += 1
        return super().prepare_request(*args, **kwargs)

    async def resolve_credentials(
        self, client: Any, config: Any, *, rejected: Any = None
    ) -> ResolvedCredentials:
        self.resolutions.append(rejected)
        token = "fresh-access" if rejected is not None else "old-access"
        return ResolvedCredentials(
            {"Authorization": "Bearer " + token}, (token, "refresh-secret"), True
        )


@pytest.fixture
def source(tmp_path: Any, monkeypatch: pytest.MonkeyPatch):
    adapter = FakeAdapter()
    snapshot = provider_adapters()
    register_provider_adapter(adapter)
    monkeypatch.setattr(debug_log, "session_debug_path", lambda sid: tmp_path / f"{sid}.jsonl")

    def loaded(sid: str) -> object:
        assert session_lock(sid).locked()
        return object()

    monkeypatch.setattr(replay, "load_game", loaded)
    prepared = adapter.prepare_request(
        [{"role": "system", "content": "Base policy."}, {"role": "user", "content": "hello"}],
        {"type": "json_schema", "json_schema": SCHEMA},
        SCHEMA,
        False,
        model="model",
        max_tokens=2048,
    )
    prepared.payload["production_only"] = "preserved"
    record = {
        "session_id": "source",
        "agent": "narrator",
        "turn_number": 3,
        "provider": adapter.name,
        "model": "model",
        "request": {
            "payload": prepared.payload,
            "messages": prepared.messages,
            "response_format": prepared.response_format,
            "max_tokens": prepared.max_tokens,
            "provider_options": {"api_base": "https://api.deepseek.com", "thinking_enabled": False},
        },
    }
    (tmp_path / "source.jsonl").write_text(json.dumps(record) + "\n")
    config = {"provider": adapter.name, "model": "model", "api_base": "https://api.deepseek.com"}
    yield SimpleNamespace(
        adapter=adapter, record=record, config=config, path=tmp_path / "source.jsonl"
    )
    restore_provider_adapters(snapshot)


def envelope(content: str = '{"ok":true}') -> dict:
    return {"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 9}}


@pytest.mark.asyncio
async def test_exact_payload_http_and_logging(source: Any) -> None:
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        assert session_lock("source").locked()
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=envelope())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await replay.replay_recorded_call(
            SimpleNamespace(server_config=source.config, llm_client=client),
            "source",
            replay.ReplayCallRequest(agent="narrator", runs=2),
        )
    assert seen == [source.record["request"]["payload"]] * 2
    assert source.adapter.preparations == 1
    assert result["payload_sha256"] == result["source_payload_sha256"]
    logs = [json.loads(line) for line in source.path.read_text().splitlines()][1:]
    assert len(logs) == 2
    assert all(log["usage"]["total_tokens"] == 9 for log in logs)
    assert all(
        log["session_id"] == "source"
        and log["turn_number"] == 3
        and log["agent"] == "http-replay:narrator"
        and log["attempt_number"] == 1
        for log in logs
    )
    assert "old-access" not in source.path.read_text()


@pytest.mark.asyncio
async def test_variant_preserves_schema_and_policy_without_adaptation(source: Any) -> None:
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=envelope())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await replay.replay_recorded_call(
            SimpleNamespace(server_config=source.config, llm_client=client),
            "source",
            replay.ReplayCallRequest(
                agent="narrator",
                append_to_system="New rule.",
                replace_old="Base policy.",
                replace_new="Edited policy.",
            ),
        )
    system = seen[0]["messages"][0]["content"]
    assert system.startswith("Edited policy.\nNew rule.\n\n\nReturn only one JSON object")
    assert system.count("Return only one JSON object") == 1
    assert result["payload_sha256"] != result["source_payload_sha256"]
    assert source.adapter.preparations == 1
    assert seen[0]["production_only"] == "preserved"


@pytest.mark.asyncio
@pytest.mark.parametrize("status,expected", [(200, 2), (401, 2)])
async def test_auth_recovery_is_one_budget(source: Any, status: int, expected: int) -> None:
    attempts = []

    async def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request.headers["Authorization"])
        return httpx.Response(401 if len(attempts) == 1 else status, json=envelope())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runtime = SimpleNamespace(server_config=source.config, llm_client=client)
        if status == 401:
            with pytest.raises(ValueError, match="authentication rejected"):
                await replay.replay_recorded_call(
                    runtime, "source", replay.ReplayCallRequest(agent="narrator")
                )
        else:
            await replay.replay_recorded_call(
                runtime, "source", replay.ReplayCallRequest(agent="narrator")
            )
    assert len(attempts) == expected
    assert attempts == ["Bearer old-access", "Bearer fresh-access"]
    assert source.adapter.resolutions[1] is not None
    logs = [json.loads(line) for line in source.path.read_text().splitlines()][1:]
    assert [entry["attempt_number"] for entry in logs] == [1, 2]
    assert "old-access" not in source.path.read_text()
    assert "fresh-access" not in source.path.read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["", "not-json", '{"wrong":true}', '{"ok":"yes"}'])
async def test_invalid_output_fails_without_generation_retry(source: Any, content: str) -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=envelope(content)))
    ) as client:
        with pytest.raises(ValueError, match="Replay provider call failed"):
            await replay.replay_recorded_call(
                SimpleNamespace(server_config=source.config, llm_client=client),
                "source",
                replay.ReplayCallRequest(agent="narrator"),
            )
    assert len(source.adapter.resolutions) == 1


@pytest.mark.asyncio
async def test_secrets_redacted_from_outputs_and_failure(source: Any) -> None:
    source.record["request"]["response_format"] = {"type": "json_object"}
    source.path.write_text(json.dumps(source.record) + "\n")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json=envelope('{"echo":"old-access refresh-secret"}'))
        )
    ) as client:
        result = await replay.replay_recorded_call(
            SimpleNamespace(server_config=source.config, llm_client=client),
            "source",
            replay.ReplayCallRequest(agent="narrator"),
        )
    assert "old-access" not in json.dumps(result)
    assert "refresh-secret" not in source.path.read_text()


@pytest.mark.asyncio
async def test_source_validation_and_missing_session(
    source: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("No network expected"))
    ) as client:
        runtime = SimpleNamespace(server_config=source.config, llm_client=client)
        runtime.server_config = {**source.config, "model": "other"}
        with pytest.raises(ValueError, match="remain active"):
            await replay.replay_recorded_call(
                runtime, "source", replay.ReplayCallRequest(agent="narrator")
            )
        runtime.server_config = source.config
        with pytest.raises(ValueError, match="No matching"):
            await replay.replay_recorded_call(
                runtime, "source", replay.ReplayCallRequest(agent="missing")
            )
        with pytest.raises(ValueError, match="out of range"):
            await replay.replay_recorded_call(
                runtime, "source", replay.ReplayCallRequest(agent="narrator", occurrence=10)
            )
        monkeypatch.setattr(replay, "load_game", lambda _: None)
        with pytest.raises(SessionNotFoundError):
            await replay.replay_recorded_call(
                runtime, "source", replay.ReplayCallRequest(agent="narrator")
            )
    assert not source.adapter.resolutions


@pytest.mark.parametrize(
    "kwargs",
    [
        {"url": "https://evil.test"},
        {"transport": "shell"},
        {"runs": 0},
        {"runs": 6},
        {"max_tokens": -1},
    ],
)
def test_request_rejects_unknown_or_invalid_factors(kwargs: dict) -> None:
    with pytest.raises(ValidationError):
        replay.ReplayCallRequest(agent="narrator", **kwargs)


@pytest.mark.asyncio
async def test_prepared_model_mismatch_fails_before_auth(source: Any) -> None:
    prepared = deepcopy(source.record["request"])
    prepared["payload"]["model"] = "other"
    async with httpx.AsyncClient() as client:
        with pytest.raises(ValueError, match="effective model"):
            await chat_completion(
                client,
                [],
                model="model",
                provider=source.adapter.name,
                api_base="https://api.deepseek.com",
                _prepared_request=PreparedRequest(
                    prepared["payload"], prepared["messages"], prepared["response_format"], 2048
                ),
            )
    assert not source.adapter.resolutions


class FakeStdin:
    def __init__(self, block: bool = False):
        self.bytes = b""
        self.block = block
        self.entered = asyncio.Event()

    def write(self, data: bytes) -> None:
        self.bytes += data

    async def drain(self) -> None:
        self.entered.set()
        if self.block:
            await asyncio.Event().wait()

    def close(self) -> None:
        pass


class FakeProcess:
    def __init__(self, stdout: bytes, stderr: bytes = b"", code: int = 0, block: bool = False):
        self.stdin = FakeStdin(block)
        self.stdout = asyncio.StreamReader()
        self.stdout.feed_data(stdout)
        self.stdout.feed_eof()
        self.stderr = asyncio.StreamReader()
        self.stderr.feed_data(stderr)
        self.stderr.feed_eof()
        self.code = code
        self.returncode = None
        self.killed = False

    async def wait(self) -> int:
        self.returncode = self.code
        return self.code

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


@pytest.mark.asyncio
async def test_curl_secrets_only_stdin_and_redacted_through_owner(
    source: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = FakeProcess(json.dumps(envelope()).encode() + b"\n200", b"old-access refresh-secret")
    invocations = []

    async def spawn(*args: Any, **kwargs: Any) -> FakeProcess:
        invocations.append((args, kwargs))
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    async with httpx.AsyncClient() as client:
        result = await replay.replay_recorded_call(
            SimpleNamespace(server_config=source.config, llm_client=client),
            "source",
            replay.ReplayCallRequest(agent="narrator", transport="curl"),
        )
    args, kwargs = invocations[0]
    assert args == ("curl", "--disable", "--config", "-")
    assert kwargs["env"] == {"PATH": "/usr/bin:/bin"}
    assert "old-access" not in repr(invocations)
    assert b"Bearer old-access" in process.stdin.bytes
    assert b"max-time = " in process.stdin.bytes and b"max-redirs = 0" in process.stdin.bytes
    assert b"location" not in process.stdin.bytes
    assert b"retry" not in process.stdin.bytes
    assert result["transport"] == "curl"
    assert "old-access" not in source.path.read_text()


@pytest.mark.asyncio
async def test_curl_cancellation_kills_child(monkeypatch: pytest.MonkeyPatch) -> None:
    process = FakeProcess(b"\n200", block=True)

    async def spawn(*args: Any, **kwargs: Any) -> FakeProcess:
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    task = asyncio.create_task(
        replay.curl_transport("https://api.deepseek.com/chat/completions", {}, {}, 1)
    )
    await process.stdin.entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert process.killed


@pytest.mark.asyncio
async def test_curl_oversize_and_error_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    process = FakeProcess(b"x" * 32 + b"\n200")

    async def spawn(*args: Any, **kwargs: Any) -> FakeProcess:
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(replay, "MAX_CAPTURE_BYTES", 512)
    process.stdout = asyncio.StreamReader()
    process.stdout.feed_data(b"x" * 513)
    process.stdout.feed_eof()
    with pytest.raises(ValueError, match="capture limit"):
        await replay.curl_transport("https://api.deepseek.com/chat/completions", {}, {}, 1)
    assert process.killed


@pytest.mark.asyncio
async def test_cli_extract_and_execute_use_mocked_owner(source: Any) -> None:
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/bootstrap":
            return httpx.Response(200, json={"access_token": "local-control"})
        if request.url.path.endswith("/debug_log"):
            return httpx.Response(200, json=[source.record])
        assert request.headers["x-tavern-token"] == "local-control"
        return httpx.Response(200, json={"runs": [{"content": "ok"}]})

    api = DebugApiClient(roleplay_transport=httpx.MockTransport(handler))
    try:
        extracted = await run(
            _parse_args(["--session-id", "source", "--agent", "narrator", "--extract-only"]), api
        )
        assert extracted["record"]["request"]["payload"] == source.record["request"]["payload"]
        assert len(extracted["payload_sha256"]) == 64
        result = await run(
            _parse_args(
                [
                    "--session-id",
                    "source",
                    "--agent",
                    "narrator",
                    "--execute",
                    "--transport",
                    "curl",
                    "--runs",
                    "4",
                ]
            ),
            api,
        )
        assert result["runs"][0]["content"] == "ok"
        assert json.loads(seen[-1].content)["transport"] == "curl"
        assert [r.url.path for r in seen] == [
            "/session/source/debug_log",
            "/bootstrap",
            "/session/source/replay",
        ]
        assert "x-tavern-token" not in api._roleplay.headers
    finally:
        await api.aclose()


@pytest.mark.asyncio
async def test_mcp_replay_forwards_owner_without_local_bootstrap(
    source: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "src.config.load_config", lambda: pytest.fail("MCP must not load local config")
    )
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/bootstrap":
            return httpx.Response(200, json={"access_token": "local-control"})
        return httpx.Response(
            200, json={"runs": [], "transport": json.loads(request.content)["transport"]}
        )

    api = DebugApiClient(roleplay_transport=httpx.MockTransport(handler))
    try:
        _, result = await create_mcp_server(api=api).call_tool(
            "replay_llm_call",
            {"session_id": "source", "agent": "narrator", "transport": "curl", "runs": 4},
        )
        assert result["transport"] == "curl"
        assert seen[-1].headers["x-tavern-token"] == "local-control"
        assert json.loads(seen[-1].content)["runs"] == 4
    finally:
        await api.aclose()
