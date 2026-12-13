"""Server-only RFC 8628 device authorization and the rotating SuperGrok grant.

Protocol reference: OpenClaw 7cfdcc6e7590f606656f782cc48eb2b1f30ac42b,
extensions/xai/{xai-oauth,provider-catalog}.ts. Reading upstream code does not establish
third-party client rights or account entitlement.

Human consent only: the owner opens the verification URL and enters the code on xAI. Nothing
here scrapes grok.com, imports cookies, accepts an API key or switches provider/credentials.
One manager owns one credential file; every grant read or rotation holds its lock, so a
refresh is single-flight and concurrent callers share one rotation.
"""

import asyncio
import math
import secrets
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from backend_logic.storage.files import JsonValue

from ..contracts import (
    BILLING_ENDPOINT,
    CATALOG_ENDPOINT,
    CLIENT_ID,
    DEVICE_ENDPOINT,
    DEVICE_GRANT,
    DISCOVERY,
    ISSUER,
    SCOPE,
    TOKEN_ENDPOINT,
    CatalogRejectedError,
    Flow,
    Model,
    OAuthError,
    Tokens,
)
from . import store
from .wire import exchange, number, text
from .wire import verification_uri as trusted_verification_uri


def default_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30, follow_redirects=False)


class OAuthManager:
    def __init__(
        self,
        credential_path: Path,
        *,
        client_factory: Callable[[], httpx.AsyncClient] = default_client,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.path = credential_path
        self.client_factory = client_factory
        self.clock = clock
        self.monotonic = monotonic
        self._lock = asyncio.Lock()
        self._flow: Flow | None = None
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._last_start = float("-inf")
        self._load_error: str | None = None
        try:
            self._tokens = store.load(credential_path)
        except OAuthError as error:
            # Invalid stored credentials still allow the reconnect UI.
            self._tokens = None
            self._load_error = str(error)
        self._models: tuple[Model, ...] = ()
        self._catalog_access: str | None = None
        self._catalog_at = 0.0

    def _publish(self, tokens: Tokens | None) -> None:
        store.persist(self.path, tokens)
        self._tokens = tokens
        self._load_error = None
        self._models = ()
        self._catalog_access = None

    async def _discover(self, client: httpx.AsyncClient) -> None:
        status, data = await exchange(client, "GET", DISCOVERY)
        grants = data.get("grant_types_supported")
        if (
            status != 200
            or data.get("issuer") != ISSUER
            or data.get("token_endpoint") != TOKEN_ENDPOINT
            or data.get("device_authorization_endpoint") != DEVICE_ENDPOINT
            or not isinstance(grants, list)
            or DEVICE_GRANT not in grants
        ):
            raise OAuthError(
                "untrusted_endpoint",
                "xAI OAuth discovery does not match the trusted protocol.",
                502,
            )

    def _parse_tokens(self, data: dict[str, JsonValue], old: Tokens | None = None) -> Tokens:
        if "scope" in data:
            scope = text(data["scope"], "scope").split()
            if not {"api:access", "grok-cli:access"}.issubset(scope):
                raise OAuthError(
                    "missing_scope", "xAI did not grant the required API access. Reconnect.", 403
                )
        if text(data.get("token_type", "Bearer"), "token type").lower() != "bearer":
            raise OAuthError("invalid_response", "xAI returned an unsupported token type.", 502)
        lifetime = number(data.get("expires_in"), "token lifetime", maximum=31_536_000)
        now = self.clock()
        return Tokens(
            text(data.get("access_token"), "access token"),
            text(data.get("refresh_token", old.refresh if old else None), "refresh token"),
            now + lifetime,
            now + lifetime - min(60, lifetime / 10),
        )

    async def start(self) -> dict[str, JsonValue]:
        async with self._lock:
            if self._closed:
                raise OAuthError("closed", "SuperGrok provider is shutting down.", 503)
            if self._flow is not None and self._flow.phase == "pending":
                raise OAuthError("flow_active", "A SuperGrok login is already in progress.", 409)
            if self.monotonic() - self._last_start < 10:
                raise OAuthError(
                    "rate_limited", "Wait a few seconds before starting another login.", 429
                )
            self._last_start = self.monotonic()
            async with self.client_factory() as client:
                await self._discover(client)
                status, data = await exchange(
                    client, "POST", DEVICE_ENDPOINT, form={"client_id": CLIENT_ID, "scope": SCOPE}
                )
            if self._closed:
                raise OAuthError("closed", "SuperGrok provider is shutting down.", 503)
            if status != 200:
                raise OAuthError("device_denied", "xAI could not start device authorization.", 403)
            lifetime = number(data.get("expires_in"), "device lifetime", maximum=3600)
            flow = Flow(
                secrets.token_urlsafe(32),
                text(data.get("device_code"), "device code"),
                text(data.get("user_code"), "user code", maximum=128),
                trusted_verification_uri(data.get("verification_uri")),
                self.clock() + lifetime,
                self.monotonic() + lifetime,
                max(1.0, number(data.get("interval", 5), "polling interval", maximum=3600)),
            )
            self._flow = flow
            self._task = asyncio.create_task(self._poll(flow), name="supergrok-device-flow")
            return flow.public()

    async def _poll(self, flow: Flow) -> None:
        try:
            async with self.client_factory() as client:
                while True:
                    remaining = flow.deadline - self.monotonic()
                    if remaining <= 0:
                        flow.phase = "expired"
                        return
                    await asyncio.sleep(min(flow.interval, remaining))
                    async with self._lock:
                        if self._closed or self._flow is not flow or flow.phase != "pending":
                            return
                        remaining = flow.deadline - self.monotonic()
                        if remaining <= 0:
                            flow.phase = "expired"
                            return
                        status, data = await exchange(
                            client,
                            "POST",
                            TOKEN_ENDPOINT,
                            form={
                                "grant_type": DEVICE_GRANT,
                                "client_id": CLIENT_ID,
                                "device_code": flow.device_code,
                            },
                            timeout=min(30, remaining),
                        )
                        if self._closed or self._flow is not flow or flow.phase != "pending":
                            return
                        if status == 200:
                            if self.monotonic() >= flow.deadline:
                                flow.phase = "expired"
                                return
                            self._publish(self._parse_tokens(data))
                            flow.phase = "connected"
                            return
                        error = data.get("error")
                        if status == 400 and error == "authorization_pending":
                            continue
                        if status == 400 and error == "slow_down":
                            flow.interval += 5
                            continue
                        flow.phase = (
                            "denied"
                            if error == "access_denied"
                            else "expired"
                            if error == "expired_token"
                            else "error"
                        )
                        # A fixed message: the provider body is never echoed.
                        flow.error = (
                            "xAI did not authorize this login. "
                            "Check account eligibility and try again."
                        )
                        return
        except asyncio.CancelledError:
            raise
        except OAuthError as error:
            flow.phase = "error"
            flow.error = str(error)
        except Exception:
            # Contain task failures without logging OAuth bodies.
            flow.phase = "error"
            flow.error = "SuperGrok login could not be saved. Try again."
        finally:
            # Retain only the public result until another attempt starts.
            flow.device_code = ""
            flow.user_code = ""
            flow.verification_uri = ""

    async def flow_status(self, nonce: str) -> dict[str, JsonValue]:
        async with self._lock:
            flow = self._flow
            if flow is None or not secrets.compare_digest(nonce, flow.nonce):
                raise OAuthError("flow_not_found", "This login flow is unavailable.", 404)
            return flow.public()

    def _interrupt_flow(self) -> asyncio.Task[None] | None:
        # All manager operations run on one event loop. Retire the flow and cancel its I/O
        # BEFORE awaiting the lock: a pending token response must not win the race against
        # the owner's cancellation intent.
        if self._flow is not None:
            self._flow.phase = "cancelled"
            self._flow.device_code = ""
            self._flow.user_code = ""
            self._flow.verification_uri = ""
        task = self._task
        if task is not None and not task.done():
            task.cancel()
        return task

    async def cancel(self, nonce: str) -> None:
        flow = self._flow
        if flow is None or not secrets.compare_digest(nonce, flow.nonce):
            raise OAuthError("flow_not_found", "This login flow is unavailable.", 404)
        just_connected = flow.phase == "connected"
        task = self._interrupt_flow()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        async with self._lock:
            # The browser may cancel after the grant arrived but before it saw the
            # completion. Cancel that flow's grant, not a later login's.
            if just_connected and self._flow is flow:
                self._publish(None)

    async def disconnect(self) -> None:
        """Clears the local grant; remote authorization is managed on xAI."""
        task = self._interrupt_flow()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        async with self._lock:
            self._publish(None)

    async def close(self) -> None:
        """Shutdown stops the ephemeral authorization, never the persisted grant."""
        self._closed = True
        if self._flow is not None and self._flow.phase == "pending":
            task = self._interrupt_flow()
        else:
            task = self._task
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        async with self._lock:
            pass

    async def connection_status(self) -> dict[str, JsonValue]:
        async with self._lock:
            return {
                "connected": self._tokens is not None,
                "expires_at": self._tokens.expires_at if self._tokens else None,
                "subscription_verified": False,
                "error": self._load_error,
            }

    async def _access_locked(
        self, client: httpx.AsyncClient, rejected_access: str | None = None
    ) -> Tokens:
        if self._closed:
            raise OAuthError("closed", "SuperGrok provider is shutting down.", 503)
        tokens = self._tokens
        if tokens is None:
            raise OAuthError(
                "login_required", "Connect your SuperGrok account before using this provider.", 401
            )
        if self.clock() < tokens.refresh_at and (
            rejected_access is None or rejected_access != tokens.access
        ):
            return tokens
        try:
            await self._discover(client)
            # Retire the rotating grant durably BEFORE sending it. A process interruption
            # after server-side consumption must require reconnect, not resurrect the last
            # refresh token from disk on the next boot.
            self._publish(None)
            status, data = await exchange(
                client,
                "POST",
                TOKEN_ENDPOINT,
                form={
                    "grant_type": "refresh_token",
                    "client_id": CLIENT_ID,
                    "refresh_token": tokens.refresh,
                },
            )
            if status != 200:
                raise OAuthError(
                    "refresh_failed",
                    "SuperGrok authorization expired or was refused. Reconnect.",
                    401,
                )
            renewed = self._parse_tokens(data, tokens)
            self._publish(renewed)
            return renewed
        except asyncio.CancelledError:
            # A cancellation can occur after the server consumed a rotating grant.
            self._publish(None)
            raise
        except Exception:
            # Any ambiguous rotating refresh invalidates the grant; it is never retried.
            self._publish(None)
            raise OAuthError(
                "reconnect_required",
                "SuperGrok refresh could not be confirmed. Reconnect safely.",
                401,
            ) from None

    async def access(self, client: httpx.AsyncClient, rejected_access: str | None = None) -> Tokens:
        async with self._lock:
            return await self._access_locked(client, rejected_access)

    async def refresh(self, client: httpx.AsyncClient) -> dict[str, JsonValue]:
        """Owner-requested rotation; concurrent requests share one exchange."""
        # Snapshot the immutable generation before waiting: concurrent callers consume one
        # rotation, not a new rotation each time the lock is released.
        observed = self._tokens
        async with self._lock:
            rejected = (
                observed.access if observed is not None and observed is self._tokens else None
            )
            tokens = await self._access_locked(client, rejected)
            return {"connected": True, "expires_at": tokens.expires_at}

    def _current_tokens_locked(self) -> Tokens:
        tokens = self._tokens
        if self._closed or tokens is None or self.clock() >= tokens.expires_at:
            raise OAuthError(
                "authorization_required",
                "A current SuperGrok authorization is required for this read-only check.",
                401,
            )
        return tokens

    async def billing(self, client: httpx.AsyncClient) -> dict[str, JsonValue]:
        """Read-only counters with the current token; never refreshes or retries.

        These counters alone do not establish included billing or authorize top-up.
        """
        async with self._lock:
            tokens = self._current_tokens_locked()
            status, data = await exchange(client, "GET", BILLING_ENDPOINT, access=tokens.access)
            if status != 200:
                raise OAuthError("billing_unavailable", "Could not read SuperGrok counters.", 502)
            config = data.get("config")
            if not isinstance(config, dict):
                raise OAuthError("invalid_response", "SuperGrok counters are invalid.", 502)
            counters: dict[str, JsonValue] = {}
            unified = config.get("isUnifiedBillingUser")
            if isinstance(unified, bool):
                counters["isUnifiedBillingUser"] = unified
            for key in ("onDemandCap", "onDemandUsed", "prepaidBalance"):
                wrapped = config.get(key)
                value = wrapped.get("val") if isinstance(wrapped, dict) else None
                if (
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and math.isfinite(value)
                    and 0 <= value <= 10**15
                ):
                    counters[key] = value
            return counters

    async def authorized_models(
        self, client: httpx.AsyncClient, *, recover: bool = True, refresh: bool = True
    ) -> tuple[Tokens, tuple[Model, ...]]:
        """The account's text-model catalog, cached 60 s per access token.

        `recover=False` (inference) raises CatalogRejectedError on a 401 so the logical call
        spends its single recovery; `refresh=False` (owner check) never rotates.
        """
        async with self._lock:
            tokens = await self._access_locked(client) if refresh else self._current_tokens_locked()
            if self._catalog_access == tokens.access and self.monotonic() - self._catalog_at < 60:
                return tokens, self._models
            status, data = await exchange(client, "GET", CATALOG_ENDPOINT, access=tokens.access)
            if status == 401:
                if not recover or not refresh:
                    raise CatalogRejectedError(tokens)
                tokens = await self._access_locked(client, tokens.access)
                status, data = await exchange(client, "GET", CATALOG_ENDPOINT, access=tokens.access)
            if status != 200:
                raise OAuthError(
                    "catalog_unavailable",
                    "Could not read your SuperGrok model catalog. Reconnect or check eligibility.",
                    403 if status in (401, 403) else 502,
                )
            models = _catalog(data)
            self._models = models
            self._catalog_access = tokens.access
            self._catalog_at = self.monotonic()
            return tokens, models


def _catalog(data: dict[str, JsonValue]) -> tuple[Model, ...]:
    rows = data.get("data")
    if not isinstance(rows, list):
        raise OAuthError("invalid_response", "xAI model catalog is invalid.", 502)
    models: list[Model] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise OAuthError("invalid_response", "xAI model catalog row is invalid.", 502)
        identifier = text(row.get("id"), "model ID", maximum=256)
        backend = row.get("api_backend")
        if backend is not None and backend not in ("responses", "chat", "language"):
            continue
        if identifier in seen:
            continue
        seen.add(identifier)
        limits = [
            int(number(row[key], key, maximum=10**9)) if key in row else None
            for key in ("context_window", "max_completion_tokens")
        ]
        models.append(Model(identifier, limits[0], limits[1]))
    if not models:
        raise OAuthError("no_models", "Your xAI account returned no eligible text models.", 403)
    return tuple(models)
