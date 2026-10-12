"""Generic dispatch/auth boundaries, without any vendor-specific client branch."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

import httpx
import pytest

from src.config import llm_request_options, load_config
from src.llm.adapters import (
    PreparedRequest,
    ResolvedCredentials,
    provider_adapters,
    register_provider_adapter,
    restore_provider_adapters,
)
from src.llm.adapters.base import ParsedResponse
from src.llm.adapters.llama_cpp import LlamaCppAdapter
from src.llm.client import AuthenticationError, chat_completion_json
from src.llm.debug_log import read_entries, redact


class ArtificialResponses(LlamaCppAdapter):
    name = "artificial_responses"
    secret_fields = ("api_key",)

    def __init__(self, *, refreshable: bool = True) -> None:
        self.refreshable = refreshable
        self.resolutions: list[ResolvedCredentials | None] = []
        self.refreshed = False
        self.payload: dict[str, Any] = {}

    def completion_url(self, api_base: str) -> str:
        return "https://example.test/responses"

    def prepare_request(
        self,
        messages: list[dict],
        response_format: dict[str, Any] | None,
        json_schema: dict[str, Any] | None,
        thinking_enabled: bool,
        *,
        model: str,
        max_tokens: int,
    ) -> PreparedRequest:
        self.payload = {
            "input": deepcopy(messages),
            "max_output_tokens": max_tokens,
            "model": model,
            "text": {"format": {"type": "json_schema"}},
        }
        # Wire representation deliberately has no response_format/messages/max_tokens.
        return PreparedRequest(self.payload, messages, response_format, max_tokens)

    async def resolve_credentials(
        self,
        client: httpx.AsyncClient,
        provider_config: Mapping[str, Any],
        *,
        rejected: ResolvedCredentials | None = None,
    ) -> ResolvedCredentials:
        self.resolutions.append(rejected)
        if rejected is not None:
            self.refreshed = True
        access = "new-access-value" if self.refreshed else "old-access-value"
        return ResolvedCredentials(
            {"Authorization": f"Bearer {access}"},
            (access, "new-refresh-value" if self.refreshed else "old-refresh-value"),
            self.refreshable,
        )

    def extract_response(self, response: object) -> ParsedResponse:
        assert isinstance(response, dict)
        return ParsedResponse(response["output_text"], response.get("usage"))


@pytest.fixture
def adapter() -> ArtificialResponses:
    snapshot = provider_adapters()
    adapter = ArtificialResponses()
    register_provider_adapter(adapter)
    yield adapter
    restore_provider_adapters(snapshot)


SCHEMA = {
    "name": "artificial",
    "schema": {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
        "additionalProperties": False,
    },
}


async def call(client: httpx.AsyncClient, **kwargs: Any) -> dict:
    return await chat_completion_json(
        client,
        [{"role": "user", "content": "hello"}],
        model="artificial",
        provider="artificial_responses",
        json_schema=SCHEMA,
        provider_config={"api_key": "static-secret-value", "model": "artificial"},
        **kwargs,
    )


async def test_payload_exact_and_semantic_validation(adapter, monkeypatch) -> None:
    bodies = []

    async def no_sleep(seconds):
        pass

    monkeypatch.setattr("src.llm.client.asyncio.sleep", no_sleep)

    def handler(request):
        bodies.append(json.loads(request.content))
        output = '{"ok":"wrong"}' if len(bodies) == 1 else '{"ok":true}'
        return httpx.Response(200, json={"output_text": output})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await call(client, retries=1) == {"ok": True}
    assert len(bodies) == len(adapter.resolutions) == 2
    assert bodies == [adapter.payload, adapter.payload]
    assert not {"messages", "max_tokens", "response_format", "stream"}.intersection(bodies[0])


async def test_refresh_once_across_generation_retries(adapter, monkeypatch) -> None:
    statuses = iter([401, 200, 401])
    sent = []

    async def no_sleep(seconds):
        pass

    monkeypatch.setattr("src.llm.client.asyncio.sleep", no_sleep)

    def handler(request):
        sent.append(request.headers["authorization"])
        status = next(statuses)
        return httpx.Response(status, json={"output_text": "invalid json"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AuthenticationError, match="rejected"):
            await call(client, retries=5)
    assert len(sent) == 3
    assert sent == ["Bearer old-access-value", "Bearer new-access-value", "Bearer new-access-value"]
    assert [item is not None for item in adapter.resolutions] == [False, True, False]


@pytest.mark.parametrize("status,refreshable", [(401, False), (403, True)])
async def test_terminal_auth_never_retries(adapter, status, refreshable) -> None:
    adapter.refreshable = refreshable
    sent = []

    def handler(request):
        sent.append(request)
        return httpx.Response(status)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AuthenticationError):
            await call(client, retries=5)
    assert len(sent) == len(adapter.resolutions) == 1


async def test_resolver_failure_safe_terminal(adapter, monkeypatch) -> None:
    async def fail(*args, **kwargs):
        raise RuntimeError("raw oauth response new-unreported-token")

    monkeypatch.setattr(adapter, "resolve_credentials", fail)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200))
    ) as client:
        with pytest.raises(AuthenticationError) as caught:
            await call(client, retries=5, session_id="auth-failure")
    assert str(caught.value) == "Provider authentication failed"
    assert "new-unreported-token" not in json.dumps(read_entries("auth-failure", 10))


async def test_cancellation_propagates(adapter, monkeypatch) -> None:
    async def cancel(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(adapter, "resolve_credentials", cancel)
    async with httpx.AsyncClient() as client:
        with pytest.raises(asyncio.CancelledError):
            await call(client)


async def test_logs_dispatches_and_recursive_redaction(adapter) -> None:
    statuses = iter([401, 200])

    def handler(request):
        status = next(statuses)
        return httpx.Response(
            status,
            json={
                "output_text": '{"ok":true}',
                "usage": {
                    "nested": {
                        "access_token": "unknown-token",
                        "echo": (
                            "old-access-value new-access-value old-refresh-value "
                            "new-refresh-value static-secret-value"
                        ),
                    }
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await call(client, session_id="credential-redaction") == {"ok": True}
    entries = read_entries("credential-redaction", 10)
    assert len(entries) == 2
    assert entries[0]["error_type"] == "HTTPStatusError"
    assert entries[1]["error"] is None
    request = entries[1]["request"]
    assert request["payload"] == adapter.payload
    assert request["response_format"] == {"type": "json_schema", "json_schema": SCHEMA}
    assert request["max_tokens"] == 1024
    serialized = json.dumps(entries)
    for secret in (
        "unknown-token",
        "old-access-value",
        "new-access-value",
        "old-refresh-value",
        "new-refresh-value",
        "static-secret-value",
    ):
        assert secret not in serialized
    assert "Authorization" not in serialized


def test_credentials_repr_hides_secrets() -> None:
    credentials = ResolvedCredentials({"Authorization": "Bearer hidden"}, ("hidden",), True)
    assert "hidden" not in repr(credentials)


def test_redaction_nested_json_and_known_text() -> None:
    value = {
        "url": "https://example.test/?token=known",
        "payload": {
            "refresh_token": "unknown",
            "data": [{"echo": "known"}],
        },
        "response": '{"access_token":"unknown"}',
    }
    safe = redact(value, ("known",))
    assert "unknown" not in json.dumps(safe)
    assert "=known" not in json.dumps(safe)
    assert redact({"accessToken": "hidden", "refresh-token": "hidden"}) == {
        "accessToken": "[REDACTED]",
        "refresh-token": "[REDACTED]",
    }
    assert redact("https://example.test/?token=a%2Fb%2Bc", ("a/b+c",)) == (
        "https://example.test/?token=[REDACTED]"
    )
    assert redact('{"ok":true}') == '{"ok":true}'
    assert redact({"key-known": {"inner-known": "value"}}, ("known",)) == {
        "key-[REDACTED]": {"inner-[REDACTED]": "value"}
    }


def test_options_snapshot_and_live_provider_defaults(adapter, tmp_path) -> None:
    config = {
        "provider": adapter.name,
        "model": "chosen",
        "api_key": "secret",
        "custom": {"nested": [1]},
    }
    options = llm_request_options(config)
    assert "api_key" not in options
    assert options["provider_config"] == config
    config["custom"]["nested"].append(2)
    assert options["provider_config"]["custom"] == {"nested": [1]}
    canonical = load_config(tmp_path / "config.json")
    assert canonical["providers"][adapter.name] == adapter.config_defaults
