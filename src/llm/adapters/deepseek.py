"""DeepSeek provider adapter."""

from __future__ import annotations

import json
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


class DeepSeekAdapter:
    """DeepSeek adapter using JSON Object mode plus local schema validation."""

    name = "deepseek"
    # Current published model IDs; must match the frontend adapter's select
    # options (tests pin the two lists together).
    model_choices: tuple[str, ...] = ("deepseek-v4-flash", "deepseek-v4-pro")
    config_defaults: dict[str, Any] = {
        "api_base": "https://api.deepseek.com",
        "api_key": "",
        "model": "deepseek-v4-flash",
        "thinking_enabled": True,
        "context_max": 524288,
        "max_tokens_narrator": 24576,
        "narrator_min_words": 150,
        "character_max_sentences": 3,
        "max_tokens_character": 12288,
        "summarizer_max_tokens": 2048,
        "llm_timeout_seconds": 60.0,
    }
    secret_fields: tuple[str, ...] = ("api_key",)
    model_required = True
    requires_secret_when_active = True
    forced_settings: dict[str, Any] = {"thinking_enabled": True}

    def completion_url(self, api_base: str) -> str:
        return f"{api_base.rstrip('/')}/chat/completions"

    def validate_api_base(self, api_base: str) -> None:
        # The stored api_key is a cloud secret: only HTTPS DeepSeek hosts may
        # ever receive it (Task 19).
        from src.llm.adapters.base import require_https_host

        require_https_host(api_base, ("api.deepseek.com",))

    async def resolve_credentials(
        self,
        client: httpx.AsyncClient,
        provider_config: Mapping[str, Any],
        *,
        rejected: ResolvedCredentials | None = None,
    ) -> ResolvedCredentials:
        api_key = str(provider_config.get("api_key", ""))
        return ResolvedCredentials(
            {"Authorization": f"Bearer {api_key}"} if api_key else {},
            (api_key,) if api_key else (),
            False,
        )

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
        prepared_messages = deepcopy(messages)
        prepared_format = response_format
        if json_schema is not None:
            schema_instruction = (
                "Return only one JSON object that conforms exactly to this JSON Schema. "
                "Do not add markdown or keys outside the schema:\n"
                f"{json.dumps(json_schema['schema'], ensure_ascii=False, separators=(',', ':'))}"
            )
            system_message = next(
                (message for message in prepared_messages if message.get("role") == "system"),
                None,
            )
            if system_message is None:
                prepared_messages.insert(0, {"role": "system", "content": schema_instruction})
            else:
                system_message["content"] = (
                    str(system_message.get("content", "")).rstrip() + "\n\n" + schema_instruction
                )
            prepared_format = {"type": "json_object"}
        # Reasoning and final JSON share the output budget.
        max_tokens = max(max_tokens, 8192 if thinking_enabled else 0)
        return PreparedRequest(
            payload={
                "model": model,
                "messages": prepared_messages,
                "max_tokens": max_tokens,
                "stream": False,
                **({"response_format": prepared_format} if prepared_format is not None else {}),
                "thinking": {"type": "enabled" if thinking_enabled else "disabled"},
                **({"reasoning_effort": "high"} if thinking_enabled else {}),
            },
            messages=prepared_messages,
            response_format=response_format,
            max_tokens=max_tokens,
        )

    def extract_response(self, response: object) -> ParsedResponse:
        parsed = extract_openai_response(response)
        usage = parsed.usage or {}
        return ParsedResponse(
            content=parsed.content,
            usage=parsed.usage,
            cache_hit_tokens=nonnegative_int(usage.get("prompt_cache_hit_tokens")),
            cache_miss_tokens=nonnegative_int(usage.get("prompt_cache_miss_tokens")),
        )
