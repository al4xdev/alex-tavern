"""llama.cpp provider adapter."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

import httpx

from src.llm.adapters.base import (
    ParsedResponse,
    PreparedRequest,
    ResolvedCredentials,
    extract_openai_response,
    nonnegative_int,
)


class LlamaCppAdapter:
    """llama.cpp adapter with native JSON Schema grammar support."""

    name = "llama_cpp"
    config_defaults: dict[str, Any] = {
        "api_base": "http://localhost:8888/v1",
        "model": "",
        "context_max": 98304,
        "max_tokens_narrator": 24576,
        "narrator_min_words": 150,
        "character_max_sentences": 3,
        "max_tokens_character": 12288,
        "summarizer_max_tokens": 2048,
        "llm_timeout_seconds": 60.0,
    }
    secret_fields: tuple[str, ...] = ()
    model_required = False
    requires_secret_when_active = False
    forced_settings: dict[str, Any] = {}

    def completion_url(self, api_base: str) -> str:
        return f"{api_base.rstrip('/')}/chat/completions" if api_base else "/v1/chat/completions"

    def validate_api_base(self, api_base: str) -> None:
        # A local model server: loopback or private LAN only. Empty is allowed
        # (client-relative default). No secret is sent, but the target is still
        # constrained (Task 19).
        if not api_base.strip():
            return
        from src.llm.adapters.base import require_loopback_or_lan

        require_loopback_or_lan(api_base)

    async def resolve_credentials(
        self,
        client: httpx.AsyncClient,
        provider_config: Mapping[str, Any],
        *,
        rejected: ResolvedCredentials | None = None,
    ) -> ResolvedCredentials:
        return ResolvedCredentials({}, (), False)

    def prepare_request(
        self,
        messages: list[dict],
        response_format: dict[str, Any] | None,
        json_schema: dict[str, Any] | None,  # noqa: ARG002
        thinking_enabled: bool,  # noqa: ARG002
        *,
        model: str,
        max_tokens: int,
    ) -> PreparedRequest:
        messages = deepcopy(messages)
        return PreparedRequest(
            {
                "model": model,
                "messages": messages,
                "max_tokens": max_tokens,
                "stream": False,
                "cache_prompt": True,
                **({"response_format": response_format} if response_format is not None else {}),
            },
            messages,
            response_format,
            max_tokens,
        )

    def extract_response(self, response: object) -> ParsedResponse:
        parsed = extract_openai_response(response)
        usage = parsed.usage or {}
        details = usage.get("prompt_tokens_details")
        hit_tokens = (
            nonnegative_int(details.get("cached_tokens")) if isinstance(details, dict) else None
        )
        prompt_tokens = nonnegative_int(usage.get("prompt_tokens"))
        miss_tokens = (
            prompt_tokens - hit_tokens
            if prompt_tokens is not None and hit_tokens is not None and prompt_tokens >= hit_tokens
            else None
        )
        return ParsedResponse(
            content=parsed.content,
            usage=parsed.usage,
            cache_hit_tokens=hit_tokens,
            cache_miss_tokens=miss_tokens,
        )
