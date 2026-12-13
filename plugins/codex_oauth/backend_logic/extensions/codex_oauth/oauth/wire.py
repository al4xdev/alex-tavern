"""Bounded JSON exchange with the fixed OpenAI endpoints; bodies never reach an error message."""

import asyncio
import json
import math

import httpx

from backend_logic.storage.files import JsonValue

from ..contracts import OAuthError

MAX_RESPONSE_BYTES = 2 * 1024 * 1024


async def exchange(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    allowed: frozenset[tuple[str, str]],
    form: dict[str, str] | None = None,
    access: str | None = None,
    empty: bool = False,
) -> tuple[int, dict[str, JsonValue]]:
    """One request to an allowlisted (url, method); no redirects, 30 s total, 2 MiB.

    `empty` accepts an empty 200 body (revocation answers without one).
    """
    if (url, method) not in allowed:
        raise OAuthError("untrusted_endpoint", "Untrusted OpenAI endpoint.", 502)
    headers = {"Accept": "application/json"}
    if access:
        headers["Authorization"] = f"Bearer {access}"
    try:
        async with (
            asyncio.timeout(30),
            client.stream(
                method, url, data=form, headers=headers, timeout=30, follow_redirects=False
            ) as response,
        ):
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise OAuthError("invalid_response", "OpenAI response is too large.", 502)
            if 300 <= response.status_code < 400:
                raise OAuthError("untrusted_endpoint", "OpenAI redirects are not permitted.", 502)
            if empty and response.status_code == 200 and not raw:
                return 200, {}
            value: JsonValue = json.loads(raw, parse_constant=_reject_constant)
            if not isinstance(value, dict):
                raise OAuthError("invalid_response", "OpenAI returned a non-object response.", 502)
            return response.status_code, value
    except httpx.HTTPError, TimeoutError:
        raise OAuthError("network_error", "Could not contact OpenAI safely.", 502) from None
    except ValueError, UnicodeError:
        raise OAuthError("invalid_response", "OpenAI returned invalid JSON.", 502) from None


def _reject_constant(name: str) -> float:
    raise ValueError(f"non-finite JSON constant {name}")


def text(value: JsonValue, label: str, maximum: int = 32768) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or any(ord(character) < 32 for character in value)
    ):
        raise OAuthError("invalid_response", f"OpenAI returned invalid {label}.", 502)
    return value


def number(value: JsonValue, label: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 < value <= 10**12
    ):
        raise OAuthError("invalid_response", f"OpenAI returned invalid {label}.", 502)
    return float(value)


def client_id(value: JsonValue) -> str:
    """An issued client id; the dynamic placeholder is never a registration."""
    issued = text(value, "issued client ID", 256)
    if issued == "dynamic_agent_client" or not all(
        character.isascii() and (character.isalnum() or character in "_-.") for character in issued
    ):
        raise OAuthError("invalid_client", "The callback did not issue a valid client ID.")
    return issued
