"""Bounded JSON exchange with the fixed xAI endpoints; bodies never reach an error message."""

import asyncio
import json
import math
from urllib.parse import urlsplit

import httpx

from backend_logic.storage.files import JsonValue

from ..contracts import (
    BILLING_ENDPOINT,
    CATALOG_ENDPOINT,
    DEVICE_ENDPOINT,
    DISCOVERY,
    TOKEN_ENDPOINT,
    OAuthError,
)

MAX_RESPONSE_BYTES = 2 * 1024 * 1024


async def exchange(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    form: dict[str, str] | None = None,
    access: str | None = None,
    timeout: float = 30,
) -> tuple[int, dict[str, JsonValue]]:
    """One request to an allowlisted URL; no redirects, total timeout and size bound.

    The billing read is GET-only without a form: it must never become an inference proxy.
    """
    if url not in (
        DISCOVERY,
        DEVICE_ENDPOINT,
        TOKEN_ENDPOINT,
        CATALOG_ENDPOINT,
        BILLING_ENDPOINT,
    ) or (url == BILLING_ENDPOINT and (method != "GET" or form is not None)):
        raise OAuthError("untrusted_endpoint", "Untrusted SuperGrok endpoint.", 502)
    headers = {"Accept": "application/json", "User-Agent": "Alex-Tavern-SuperGrok/0.2"}
    if access:
        headers["Authorization"] = f"Bearer {access}"
    bounded = max(0.1, timeout)
    try:
        async with (
            asyncio.timeout(bounded),
            client.stream(
                method,
                url,
                data=form,
                headers=headers,
                timeout=bounded,
                follow_redirects=False,
            ) as response,
        ):
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise OAuthError("invalid_response", "xAI response exceeds size limit.", 502)
            status = response.status_code
            if 300 <= status < 400:
                raise OAuthError("untrusted_endpoint", "xAI redirects are not permitted.", 502)
            value: JsonValue = json.loads(raw, parse_constant=_reject_constant)
            if not isinstance(value, dict):
                raise OAuthError("invalid_response", "xAI returned a non-object response.", 502)
            return status, value
    except httpx.HTTPError, TimeoutError:
        raise OAuthError(
            "network_error", "Could not contact xAI. Try again or reconnect.", 502
        ) from None
    except ValueError, UnicodeError:
        raise OAuthError(
            "invalid_response", "xAI returned an invalid JSON response.", 502
        ) from None


def _reject_constant(name: str) -> float:
    raise ValueError(f"non-finite JSON constant {name}")


def text(value: JsonValue, label: str, *, maximum: int = 8192) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
        or any(ord(character) < 32 for character in value)
    ):
        raise OAuthError("invalid_response", f"xAI returned invalid {label}.", 502)
    return value.strip()


def number(value: JsonValue, label: str, *, maximum: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (float, int))
        or not math.isfinite(value)
        or value <= 0
        or value > maximum
    ):
        raise OAuthError("invalid_response", f"xAI returned invalid {label}.", 502)
    return float(value)


def verification_uri(value: JsonValue) -> str:
    """Only an https xAI page without credentials or fragment may be shown as a link."""
    uri = text(value, "verification URL", maximum=2048)
    parts = urlsplit(uri)
    if (
        parts.scheme != "https"
        or parts.hostname not in ("auth.x.ai", "accounts.x.ai", "grok.com")
        or parts.username is not None
        or parts.password is not None
        or parts.netloc != parts.hostname
        or parts.fragment
    ):
        raise OAuthError("untrusted_endpoint", "xAI returned an untrusted verification URL.", 502)
    return uri
