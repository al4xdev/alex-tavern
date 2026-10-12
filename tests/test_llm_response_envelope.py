"""Decoded provider evidence survives extraction failures without leaking grants."""

import json

import httpx
import pytest

from src.llm.adapters import provider_adapters, register_provider_adapter, restore_provider_adapters
from src.llm.adapters.base import (
    ParsedResponse,
    PreparedRequest,
    ProviderResponseError,
    ResolvedCredentials,
)
from src.llm.adapters.llama_cpp import LlamaCppAdapter
from src.llm.client import chat_completion
from src.llm.debug_log import _response_evidence, read_entries


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("failure", [False, True])
async def test_envelope_survives_extract_error_and_redacts(tmp_path, monkeypatch, stream, failure):
    monkeypatch.setattr(
        "src.llm.debug_log.session_debug_path", lambda sid: tmp_path / (sid + ".jsonl")
    )
    body = {
        "type": "response.completed",
        "response": {"status": "completed", "output": []},
        "echo": "ACCESS-SENTINEL",
        "id_token": "unknown-field-secret",
    }

    class Probe(LlamaCppAdapter):
        name = "envelope_probe"

        async def resolve_credentials(self, client, provider_config, *, rejected=None):
            return ResolvedCredentials(
                {"Authorization": "Bearer ACCESS-SENTINEL"}, ("ACCESS-SENTINEL",), False
            )

        def completion_url(self, api_base):
            return "https://example.test/responses"

        def prepare_request(
            self, messages, response_format, json_schema, thinking_enabled, *, model, max_tokens
        ):
            return PreparedRequest(
                {"model": model, "stream": stream}, messages, response_format, max_tokens
            )

        def extract_response(self, response):
            if failure:
                raise ProviderResponseError("no final text")
            return ParsedResponse('{"ok":true}', None)

    snapshot = provider_adapters()
    register_provider_adapter(Probe())
    try:

        def upstream(request):
            if stream:
                raw = "event: response.completed\ndata: " + json.dumps(body) + "\n\n"
                return httpx.Response(200, content=raw)
            return httpx.Response(200, json=body)

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            args = {"provider": "envelope_probe", "model": "model", "session_id": "probe"}
            if failure:
                with pytest.raises(ProviderResponseError):
                    await chat_completion(
                        client, [{"role": "user", "content": "synthetic"}], **args
                    )
            else:
                await chat_completion(client, [{"role": "user", "content": "synthetic"}], **args)
        entry = read_entries("probe", 1)[0]
        evidence = entry["response_envelope"]
        assert evidence["capture"] == "complete"
        decoded = evidence["body"][0]["data"] if stream else evidence["body"]
        assert decoded["response"]["output"] == []
        assert decoded["echo"] == decoded["id_token"] == "[REDACTED]"
        serialized = json.dumps(entry)
        assert "ACCESS-SENTINEL" not in serialized and "unknown-field-secret" not in serialized
        assert (entry["error"] is not None) == failure
    finally:
        restore_provider_adapters(snapshot)


def test_oversize_evidence_is_explicitly_omitted_not_truncated():
    evidence = _response_evidence({"text": "x" * (4 * 1024 * 1024)}, ())
    assert evidence["capture"] == "omitted"
    assert evidence["reason"] == "size_limit"
    assert "body" not in evidence
    assert evidence["size_bytes"] > 4 * 1024 * 1024


def test_no_response_evidence_before_dispatch():
    assert _response_evidence(None, ()) is None


def test_known_secret_split_across_deltas_and_text_parts_is_redacted():
    raw = [
        {"event": "delta", "data": {"delta": "ACCESS-"}},
        {"event": "delta", "data": {"delta": "SENTINEL"}},
        {"event": "done", "data": {"content": [{"text": "ACCESS-"}, {"text": "SENTINEL"}]}},
    ]
    evidence = _response_evidence(raw, ("ACCESS-SENTINEL",))
    serialized = json.dumps(evidence)
    assert "ACCESS-" not in serialized and "SENTINEL" not in serialized
    assert evidence["body"][0]["data"]["delta"] == "[REDACTED]"
    assert raw[0]["data"]["delta"] == "ACCESS-"  # Extraction still sees the original stream.
