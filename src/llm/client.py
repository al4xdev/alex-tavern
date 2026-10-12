"""Provider-neutral HTTP, output policy, parsing, and retry layer."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Any, cast

import httpx

from src.config import llm_request_options
from src.llm.adapters import get_provider_adapter
from src.llm.adapters.base import CredentialRejectedError, PreparedRequest, ResolvedCredentials
from src.llm.debug_log import LlmCallOutcome, LlmCallRequest, log_llm_call, redact
from src.llm.http_body import decode_http_body, post_stream_body
from src.llm.schema import JSONSchemaValidationError, validate_json_schema

DEFAULT_LLM_TIMEOUT_SECONDS = 60.0


class AuthenticationError(ValueError):
    """Terminal, deliberately non-sensitive credential resolution failure."""


@dataclass(slots=True)
class _CredentialBudget:
    # Shared by all generation retries of a single logical JSON call.
    recovery_used: bool = False
    sensitive_values: set[str] = field(default_factory=set, repr=False)


def resolve_llm_timeout(config: dict) -> float:
    """Return a positive configured timeout or the application default."""
    value = config.get("llm_timeout_seconds", DEFAULT_LLM_TIMEOUT_SECONDS)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    return DEFAULT_LLM_TIMEOUT_SECONDS


def normalize_generated_text(text: str) -> str:
    """Enforce the product's punctuation rule on generated, user-visible text."""
    return text.replace(" — ", ", ").replace("—", ", ").replace(" – ", "-").replace("–", "-")


async def chat_completion(
    client: httpx.AsyncClient,
    messages: list[dict],
    *,
    model: str = "",
    language: str = "",
    response_format: dict | None = None,
    max_tokens: int = 1024,
    timeout: float = DEFAULT_LLM_TIMEOUT_SECONDS,
    session_id: str = "",
    turn_number: int = 0,
    agent: str = "",
    attempt_number: int = 1,
    provider: str = "llama_cpp",
    api_base: str = "",
    provider_config: Mapping[str, Any] | None = None,
    thinking_enabled: bool = False,
    validation_schema: dict[str, Any] | None = None,
    json_schema: dict[str, Any] | None = None,
    guard_retry: str = "",
    operation_id: str = "",
    _credential_budget: _CredentialBudget | None = None,
    _prepared_request: PreparedRequest | None = None,
    _transport: Callable[[str, dict[str, Any], dict[str, str], float], Awaitable[httpx.Response]]
    | None = None,
) -> str:
    """Calls /v1/chat/completions and returns ``content`` as string.

    Args:
        client: Shared httpx.AsyncClient.
        messages: List of messages in OpenAI format.
        model: Model name.
        language: Response language to inject (optional). Regardless,
            every call receives the instruction to avoid em/en dashes.
        response_format: ``{"type": "json_object"}`` or ``None``.
        max_tokens: Maximum tokens in the response.
        timeout: Timeout in seconds.
        session_id: If provided, records this call in the raw session log
            (``.data/sessions/{session_id}/debug.jsonl``).
        turn_number: Number of the turn/step that triggered the call (log).
        agent: Who triggered the call, for example "narrator",
            "narrator_suggest", "opening_suggest" or "character:<name>" (log).

    Returns:
        Content of the response message (string).

    Raises:
        httpx.HTTPError: If the HTTP call fails.
        KeyError: If the response is not in the expected format.
    """
    extra_instructions: list[str] = []
    if language:
        extra_instructions.append(f"Always respond and write in {language}.")
    extra_instructions.append(
        "Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
        "use commas, periods, or parentheses instead."
    )

    messages = [deepcopy(m) for m in messages]
    system_msg = None
    for msg in messages:
        if msg.get("role") == "system":
            system_msg = msg
            break

    instruction = "".join(f"\n- {line}" for line in extra_instructions)
    if system_msg:
        system_content = system_msg.get("content", "")
        if instruction not in system_content:
            system_msg["content"] = system_content.rstrip() + instruction
    else:
        messages.insert(0, {"role": "system", "content": instruction.strip()})

    # The adapter owns capability adaptation, so the payload is assembled from
    # what it prepared — never assembled first and patched afterwards.
    adapter = get_provider_adapter(provider)
    # Replay consumes the recorded production body without a second adaptation.
    if _prepared_request is not None:
        adapter.validate_api_base(api_base)
        if _prepared_request.payload.get("model") != model:
            raise ValueError("Prepared request model does not match effective model")
        prepared = deepcopy(_prepared_request)
    else:
        prepared = adapter.prepare_request(
            messages,
            response_format,
            json_schema,
            thinking_enabled,
            model=model,
            max_tokens=max_tokens,
        )
    requested_format = response_format
    messages = prepared.messages
    response_format = prepared.response_format
    max_tokens = prepared.max_tokens
    payload = prepared.payload
    request_url = adapter.completion_url(api_base)
    provider_config = deepcopy(dict(provider_config or {}))
    # Replay may override the configured model. Authorization must validate the
    # request's effective model/endpoint, not a stale model in the config snapshot.
    provider_config.update(model=model, api_base=api_base, thinking_enabled=thinking_enabled)
    budget = _credential_budget or _CredentialBudget()
    budget.sensitive_values.update(
        str(provider_config[key]) for key in adapter.secret_fields if provider_config.get(key)
    )

    logged_request = LlmCallRequest(
        agent=agent,
        model=model,
        messages=messages,
        max_tokens=max_tokens,
        response_format=response_format,
        provider=provider,
        api_base=api_base,
        thinking_enabled=thinking_enabled,
        guard_retry=guard_retry,
        operation_id=operation_id,
        payload=payload,
    )
    started = time.perf_counter()
    # None only while nothing has been received: the failure log needs to record
    # "no content" distinctly from an empty string. Every path that returns has
    # assigned the provider's string.
    content: str | None = None
    usage: dict[str, Any] | None = None
    cache_hit_tokens: int | None = None
    cache_miss_tokens: int | None = None
    logged_attempt = attempt_number
    response_envelope: object | None = None

    def record(error: BaseException | None) -> None:
        log_llm_call(
            session_id,
            turn_number,
            replace(logged_request, sensitive_values=tuple(budget.sensitive_values)),
            LlmCallOutcome(
                content=content,
                error=error,
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
                attempt_number=logged_attempt,
                usage=usage,
                cache_hit_tokens=cache_hit_tokens,
                cache_miss_tokens=cache_miss_tokens,
                response_envelope=response_envelope,
            ),
        )

    rejected: ResolvedCredentials | None = None
    while True:
        started = time.perf_counter()
        response_envelope = None
        try:
            try:
                credentials = await adapter.resolve_credentials(
                    client,
                    provider_config,
                    rejected=rejected,
                )
            except CredentialRejectedError as error:
                budget.sensitive_values.update(error.credentials.sensitive_values)
                if budget.recovery_used or not error.credentials.refreshable:
                    raise AuthenticationError("Provider authentication rejected") from None
                record(error)
                logged_attempt += 1
                budget.recovery_used = True
                rejected = error.credentials
                continue
            except Exception:
                # OAuth response bodies and exception chains may contain tokens.
                # Expose only a fixed safe failure; cancellation is not swallowed.
                raise AuthenticationError("Provider authentication failed") from None
            budget.sensitive_values.update(credentials.sensitive_values)
            if _transport is None and payload.get("stream") is True:
                r = await post_stream_body(
                    client, request_url, payload, credentials.headers, timeout
                )
            elif _transport is None:
                r = await client.post(
                    request_url,
                    json=payload,
                    headers=credentials.headers,
                    timeout=httpx.Timeout(timeout),
                )
            else:
                r = await _transport(request_url, payload, credentials.headers, timeout)
            try:
                r.raise_for_status()
            except httpx.HTTPStatusError as error:
                if r.status_code == 401 and credentials.refreshable and not budget.recovery_used:
                    record(error)
                    logged_attempt += 1
                    budget.recovery_used = True
                    rejected = credentials
                    continue
                raise
            response_envelope = decode_http_body(r, stream=payload.get("stream") is True)
            parsed_response = adapter.extract_response(response_envelope)
            content = parsed_response.content
            usage = parsed_response.usage
            cache_hit_tokens = parsed_response.cache_hit_tokens
            cache_miss_tokens = parsed_response.cache_miss_tokens
            if requested_format is not None or json_schema is not None:
                if not content or not content.strip():
                    raise json.JSONDecodeError("Empty response from LLM", content or "", 0)
                parsed = json.loads(content)
                schema = validation_schema
                if schema is None and json_schema is not None:
                    schema = json_schema["schema"]
                if schema is not None:
                    validate_json_schema(parsed, schema)
        except Exception as error:
            record(error)
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (
                401,
                403,
            ):
                raise AuthenticationError("Provider authentication rejected") from None
            raise
        record(None)
        return content


async def chat_completion_json(
    client: httpx.AsyncClient,
    messages: list[dict],
    *,
    model: str = "",
    language: str = "",
    max_tokens: int = 1024,
    json_schema: dict | None = None,
    retries: int = 2,
    timeout: float = DEFAULT_LLM_TIMEOUT_SECONDS,
    session_id: str = "",
    turn_number: int = 0,
    agent: str = "",
    provider: str = "llama_cpp",
    api_base: str = "",
    provider_config: Mapping[str, Any] | None = None,
    thinking_enabled: bool = False,
    guard_retry: str = "",
    operation_id: str = "",
) -> dict:
    """Wrapper that forces JSON output and performs ``json.loads()``.

    If ``json_schema`` is provided (``{"name": ..., "schema": {...}}``), it uses
    ``response_format: {"type": "json_schema", "json_schema": ...}`` — the output
    is grammar-constrained on the server. Without schema, it falls back to
    ``{"type": "json_object"}``.

    Performs retries with exponential backoff if the returned JSON is malformed,
    if the content is empty, or if the server returns a transient HTTP error.
    Definitive client errors (4xx except 408/429) fail fast: resending the same
    request cannot fix them, so no retry budget is spent on them.

    Args:
        client: Shared httpx.AsyncClient.
        messages: List of messages in OpenAI format.
        model: Model name.
        language: Response language to inject (optional). Regardless,
            every call receives the instruction to avoid em/en dashes.
        max_tokens: Maximum tokens in the response.
        json_schema: Optional schema for structured output via grammar.
        retries: Number of retries if invalid response (backoff: 0.5s, 1s, ...).
        timeout: Timeout in seconds.
        session_id: Passed to the raw log (see ``chat_completion``).
        turn_number: Passed to the raw log.
        agent: Passed to the raw log.

    Returns:
        Parsed JSON as a dict.

    Raises:
        ValueError: If a valid JSON cannot be obtained after N+1 attempts.
    """
    requested_format: dict[str, Any] = (
        {"type": "json_schema", "json_schema": json_schema}
        if json_schema is not None
        else {"type": "json_object"}
    )
    last_error: Exception | None = None
    attempts_made = 0
    credential_budget = _CredentialBudget()
    for attempt in range(retries + 1):
        attempts_made = attempt + 1
        try:
            content = await chat_completion(
                client,
                messages,
                model=model,
                language=language,
                response_format=requested_format,
                max_tokens=max_tokens,
                timeout=timeout,
                session_id=session_id,
                turn_number=turn_number,
                agent=agent,
                attempt_number=attempt + 1,
                provider=provider,
                api_base=api_base,
                provider_config=provider_config,
                _credential_budget=credential_budget,
                thinking_enabled=thinking_enabled,
                validation_schema=json_schema["schema"] if json_schema is not None else None,
                json_schema=json_schema,
                guard_retry=guard_retry,
                operation_id=operation_id,
            )
            return cast(dict, json.loads(content))
        except (
            json.JSONDecodeError,
            JSONSchemaValidationError,
            KeyError,
            httpx.HTTPStatusError,
            httpx.RequestError,
        ) as e:
            last_error = e
            if _is_unretryable(e):
                break
            if attempt < retries:
                await asyncio.sleep(0.5 * (2**attempt))  # backoff: 0.5s, 1s
            continue

    raise ValueError(
        f"Could not obtain valid JSON after {attempts_made} attempts. "
        f"Last error: {redact(str(last_error), tuple(credential_budget.sensitive_values))}"
    )


async def call_agent(
    client: httpx.AsyncClient,
    config: dict,
    messages: list[dict],
    *,
    agent: str,
    json_schema: dict,
    max_tokens: int,
    session_id: str = "",
    turn_number: int = 0,
    retries: int = 2,
    use_configured_language: bool = True,
    guard_retry: str = "",
    operation_id: str = "",
) -> dict:
    """One structured call from a named agent, with transport taken from config.

    Model, language, timeout and provider options belong to the active
    configuration and are resolved here, so no agent repeats them. What stays
    explicit is what genuinely differs per agent: its name in the log, its JSON
    contract and its token budget.

    ``session_id``/``turn_number`` only feed the raw call log; there are no
    invisible model calls (AGENTS.md section 5).
    """
    return await chat_completion_json(
        client,
        messages,
        model=config.get("model", ""),
        language=config.get("language", "") if use_configured_language else "",
        max_tokens=max_tokens,
        timeout=resolve_llm_timeout(config),
        json_schema=json_schema,
        retries=retries,
        session_id=session_id,
        turn_number=turn_number,
        agent=agent,
        guard_retry=guard_retry,
        operation_id=operation_id,
        **llm_request_options(config),
    )


def _is_unretryable(error: Exception) -> bool:
    """A definitive client error: resending the identical request cannot fix it.

    408 (request timeout) and 429 (rate limit) are transient by definition and
    keep their retry budget; every other 4xx means the request itself is wrong.
    """
    if not isinstance(error, httpx.HTTPStatusError):
        return False
    status = error.response.status_code
    return 400 <= status < 500 and status not in (408, 429)
