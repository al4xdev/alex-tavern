"""Official public-client Sign in with ChatGPT and the rotating account grants.

Reference: https://developers.openai.com/siwc/token-sharing-open-source/sign-in.md. No copied
Codex CLI login, private ChatGPT backend or API key. Human consent happens on OpenAI: the owner
opens the authorization URL and the browser returns to a one-shot loopback listener on the
backend host. State, PKCE (S256), OIDC identity and the granted plan-use scopes are verified
before an account becomes active. One manager owns one credential file; grant reads and
rotations hold its lock, so a refresh is single-flight.
"""

import asyncio
import base64
import contextlib
import hashlib
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx

from backend_logic.storage.files import JsonValue

from ..contracts import (
    AUTHORIZE_ENDPOINT,
    BASE_URL,
    CATALOG_ENDPOINT,
    DISCOVERY,
    ISSUER,
    JWKS_ENDPOINT,
    REQUIRED_SCOPES,
    SCOPE,
    TOKEN_ENDPOINT,
    CatalogRejectedError,
    Flow,
    Grant,
    Model,
    OAuthError,
    Registration,
)
from . import callback, store
from .identity import KeyCache
from .wire import client_id, exchange, number, text

FIXED_ROUTES = frozenset(
    {
        (DISCOVERY, "GET"),
        (JWKS_ENDPOINT, "GET"),
        (TOKEN_ENDPOINT, "POST"),
        (CATALOG_ENDPOINT, "GET"),
    }
)


def default_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30, follow_redirects=False)


class OAuthManager:
    def __init__(
        self,
        credential_path: Path,
        *,
        client_factory: Callable[[], httpx.AsyncClient] = default_client,
        clock: Callable[[], float] = time.time,
        flow_lifetime: float = 600,
    ) -> None:
        self.path = credential_path
        self.client_factory = client_factory
        self.clock = clock
        self.flow_lifetime = flow_lifetime
        self._lock = asyncio.Lock()
        self._flow: Flow | None = None
        self._server: asyncio.Server | None = None
        self._expiry_task: asyncio.Task[None] | None = None
        self._callbacks: set[asyncio.Task[None]] = set()
        self._closed = False
        self._keys = KeyCache(clock)
        self._revocation: str | None = None
        self._error: str | None = None
        try:
            self._accounts = store.load(credential_path)
        except OSError, ValueError, TypeError, KeyError, OAuthError:
            # Invalid stored credentials still allow the reconnect UI.
            self._accounts = store.fresh()
            self._error = "Stored ChatGPT credentials are invalid; reconnect."

    def _persist(self) -> None:
        store.persist(self.path, self._accounts)
        self._error = None

    async def _request(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        form: dict[str, str] | None = None,
        access: str | None = None,
        empty: bool = False,
    ) -> tuple[int, dict[str, JsonValue]]:
        allowed = FIXED_ROUTES
        if self._revocation is not None:
            allowed = allowed | {(self._revocation, "POST")}
        return await exchange(
            client, method, url, allowed=allowed, form=form, access=access, empty=empty
        )

    async def _discover(self, client: httpx.AsyncClient) -> None:
        status, value = await self._request(client, "GET", DISCOVERY)
        expected = {
            "issuer": ISSUER,
            "authorization_endpoint": AUTHORIZE_ENDPOINT,
            "token_endpoint": TOKEN_ENDPOINT,
            "jwks_uri": JWKS_ENDPOINT,
        }
        if status != 200 or any(value.get(key) != url for key, url in expected.items()):
            raise OAuthError(
                "untrusted_endpoint", "OpenAI discovery does not match trusted endpoints.", 502
            )
        revoke = value.get("revocation_endpoint")
        revocation: str | None = None
        if revoke is not None:
            revocation = text(revoke, "revocation endpoint", 2048)
            parts = urlsplit(revocation)
            if (
                parts.scheme != "https"
                or parts.netloc != "auth.openai.com"
                or parts.query
                or parts.fragment
                or not parts.path.startswith("/api/accounts/")
            ):
                raise OAuthError("untrusted_endpoint", "Untrusted revocation endpoint.", 502)
        self._revocation = revocation

    async def _verify(
        self,
        client: httpx.AsyncClient,
        token: str,
        issued: str,
        nonce: str | None,
        subject: str | None = None,
    ) -> tuple[str, str | None]:
        async def fetch() -> tuple[int, dict[str, JsonValue]]:
            return await self._request(client, "GET", JWKS_ENDPOINT)

        return await self._keys.verify(
            token, fetch=fetch, client_id=issued, nonce=nonce, subject=subject
        )

    def _parse_grant(self, value: dict[str, JsonValue], old: Grant | None = None) -> Grant:
        # OAuth refresh may omit an unchanged scope; an initial grant must prove plan use
        # explicitly before any credential is published.
        scopes = (
            tuple(text(value["scope"], "granted scopes").split())
            if "scope" in value
            else old.scopes
            if old is not None
            else ()
        )
        if not REQUIRED_SCOPES.issubset(scopes):
            raise OAuthError("missing_scope", "ChatGPT plan usage was not authorized.", 403)
        if text(value.get("token_type"), "token type").lower() != "bearer":
            raise OAuthError("invalid_response", "OpenAI returned an unsupported token type.", 502)
        lifetime = number(value.get("expires_in"), "token lifetime")
        now = self.clock()
        earliest = number(value.get("earliest_refresh_at", now), "earliest refresh time")
        if earliest > now + lifetime:
            raise OAuthError("invalid_response", "OpenAI returned an invalid refresh window.", 502)
        return Grant(
            text(value.get("access_token"), "access token"),
            text(value.get("refresh_token"), "replacement refresh token"),
            text(value.get("id_token", old.id_token if old is not None else None), "ID token"),
            scopes,
            now + lifetime,
            max(earliest, now + lifetime - min(60, lifetime / 10)),
            earliest,
        )

    async def start(
        self, client: httpx.AsyncClient, registration_id: str | None = None
    ) -> dict[str, JsonValue]:
        async with self._lock:
            if self._closed:
                raise OAuthError("closed", "ChatGPT provider is shutting down.", 503)
            if self._flow is not None and self._flow.phase in ("pending", "exchanging"):
                raise OAuthError("flow_active", "A ChatGPT login is already pending.", 409)
            record = self._accounts.registrations.get(registration_id) if registration_id else None
            if registration_id and record is None:
                raise OAuthError("unknown_account", "Choose an existing account registration.", 404)
            await self._discover(client)
            if self._closed:
                raise OAuthError("closed", "ChatGPT provider is shutting down.", 503)
            self._persist()  # The host identity exists durably before first authorization.
            server = await asyncio.start_server(self._accept, "127.0.0.1", 0, limit=16384)
            self._server = server
            if self._closed:
                server.close()
                await server.wait_closed()
                raise OAuthError("closed", "ChatGPT provider is shutting down.", 503)
            port: int = server.sockets[0].getsockname()[1]
            flow = Flow(
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(64),
                f"http://127.0.0.1:{port}/auth/callback",
                registration_id,
                record.client_id if record is not None else "dynamic_agent_client",
                self.clock() + self.flow_lifetime,
            )
            self._flow = flow
            challenge = hashlib.sha256(flow.verifier.encode()).digest()
            params = {
                "client_id": flow.client_id,
                "ext_agent_host_id": self._accounts.host_id,
                "response_type": "code",
                "redirect_uri": flow.redirect_uri,
                "scope": SCOPE,
                "resource": BASE_URL,
                "state": flow.state,
                "nonce": flow.nonce,
                "code_challenge_method": "S256",
                "code_challenge": base64.urlsafe_b64encode(challenge).decode().rstrip("="),
            }
            if record is not None:
                # Deliberately no id_token_hint: credentials never enter browser JS. The
                # documented selector flow stays valid with the issued client id.
                if record.email:
                    params["login_hint"] = record.email
            else:
                params["agent_name_hint"] = "Alex Tavern"
            self._expiry_task = asyncio.create_task(self._expire(flow), name="codex-oauth-expiry")
            return {
                **flow.public(),
                "authorization_url": f"{AUTHORIZE_ENDPOINT}?{urlencode(params)}",
            }

    async def _expire(self, flow: Flow) -> None:
        await asyncio.sleep(self.flow_lifetime)
        if self._flow is flow and flow.phase in ("pending", "exchanging"):
            await self.cancel(flow.flow_id, phase="expired")

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self.answer(reader, writer), name="codex-oauth-callback")
        self._callbacks.add(task)
        task.add_done_callback(self._callbacks.discard)

    async def answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Serve one loopback callback; the page never reflects query values."""
        status = 400
        try:
            async with asyncio.timeout(30):
                head = await reader.readuntil(b"\r\n\r\n")
                flow = self._flow
                if flow is None:
                    raise ValueError("no flow")
                query = callback.parse(head, netloc=urlsplit(flow.redirect_uri).netloc)
                await self.complete(query)
                status = 200
        except (
            OAuthError,
            ValueError,
            UnicodeError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            TimeoutError,
            OSError,
        ):
            pass
        finally:
            body = b"ChatGPT sign-in finished. Return to Alex Tavern to check its status."
            reason = "OK" if status == 200 else "Bad Request"
            writer.write(
                (
                    f"HTTP/1.1 {status} {reason}\r\nCache-Control: no-store\r\n"
                    "Content-Type: text/plain; charset=utf-8\r\nConnection: close\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n"
                ).encode()
                + body
            )
            with contextlib.suppress(ConnectionError, OSError):
                await writer.drain()
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()

    async def complete(self, query: dict[str, str]) -> None:
        async with self._lock:
            flow = self._flow
            if (
                self._closed
                or flow is None
                or flow.phase != "pending"
                or self.clock() >= flow.expires_at
                or not secrets.compare_digest(query.get("state", ""), flow.state)
            ):
                raise OAuthError("invalid_state", "This ChatGPT callback is not valid.")
            flow.phase = "exchanging"  # One-time consumption happens before network I/O.
            published: Registration | None = None
            try:
                if query.get("error"):
                    raise OAuthError("denied", "ChatGPT did not authorize this login.", 403)
                issued = client_id(query.get("client_id", flow.client_id))
                if flow.registration_id and issued != flow.client_id:
                    raise OAuthError(
                        "invalid_client", "ChatGPT returned a different client registration."
                    )
                old = (
                    self._accounts.registrations.get(flow.registration_id)
                    if flow.registration_id
                    else None
                )
                async with self.client_factory() as client:
                    status, value = await self._request(
                        client,
                        "POST",
                        TOKEN_ENDPOINT,
                        form={
                            "grant_type": "authorization_code",
                            "client_id": issued,
                            "code": text(query.get("code"), "authorization code", 4096),
                            "code_verifier": flow.verifier,
                            "redirect_uri": flow.redirect_uri,
                            "resource": BASE_URL,
                        },
                    )
                    if status != 200:
                        raise OAuthError(
                            "exchange_failed",
                            "ChatGPT code exchange failed; start a fresh login.",
                            403,
                        )
                    grant = self._parse_grant(value)
                    subject, email = await self._verify(
                        client,
                        grant.id_token,
                        issued,
                        flow.nonce,
                        old.subject if old is not None else None,
                    )
                if self._closed or flow.phase != "exchanging" or self.clock() >= flow.expires_at:
                    raise OAuthError("expired", "ChatGPT sign-in expired or was cancelled.")
                registration = flow.registration_id or secrets.token_urlsafe(24)
                published = Registration(
                    registration,
                    issued,
                    subject,
                    email,
                    old.label
                    if old is not None
                    else f"ChatGPT {len(self._accounts.registrations) + 1}",
                    grant,
                )
                self._accounts.registrations[registration] = published
                self._accounts.active = registration
                self._persist()
                flow.phase = "connected"
            except OAuthError as error:
                flow.phase = "denied" if error.code == "denied" else "error"
                flow.error = str(error)
                raise
            except OSError:
                flow.phase = "error"
                flow.error = "ChatGPT sign-in could not be saved."
                # Never retain an unpublished grant in memory.
                if published is not None:
                    published.grant = None
                raise OAuthError("storage_error", flow.error, 500) from None
            finally:
                flow.state = flow.nonce = flow.verifier = ""
                if self._server is not None:
                    self._server.close()
                if (
                    self._expiry_task is not None
                    and self._expiry_task is not asyncio.current_task()
                ):
                    self._expiry_task.cancel()

    async def status(self, flow_id: str | None = None) -> dict[str, JsonValue]:
        async with self._lock:
            if flow_id:
                if self._flow is None or not secrets.compare_digest(flow_id, self._flow.flow_id):
                    raise OAuthError("flow_not_found", "This login flow is unavailable.", 404)
                return self._flow.public()
            active = self._accounts.current()
            grant = active.grant if active is not None else None
            accounts: list[JsonValue] = [
                {
                    "registration_id": record.registration_id,
                    "label": record.label,
                    "email": record.email,
                    "connected": record.grant is not None,
                }
                for record in self._accounts.registrations.values()
            ]
            return {
                "connected": grant is not None,
                "active_registration": self._accounts.active,
                "accounts": accounts,
                "expires_at": grant.expires_at if grant is not None else None,
                "quota": None,
                "subscription_verified": False,
                "error": self._error,
            }

    async def cancel(self, flow_id: str | None = None, *, phase: str = "cancelled") -> None:
        flow = self._flow
        if flow_id and (flow is None or not secrets.compare_digest(flow_id, flow.flow_id)):
            raise OAuthError("flow_not_found", "This login flow is unavailable.", 404)
        if flow is not None and flow.phase in ("pending", "exchanging"):
            flow.phase = "expired" if phase == "expired" else "cancelled"
            flow.state = flow.nonce = flow.verifier = ""
        if self._server is not None:
            self._server.close()
        current = asyncio.current_task()
        tasks = [task for task in self._callbacks if task is not current]
        if self._expiry_task is not None and self._expiry_task is not current:
            tasks.append(self._expiry_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        # Python 3.12+ waits for accepted connections too; those callbacks are cancelled
        # first or an in-flight token exchange would deadlock shutdown.
        if self._server is not None:
            await self._server.wait_closed()
        async with self._lock:
            pass

    async def disconnect(self, client: httpx.AsyncClient) -> dict[str, JsonValue]:
        """Attempt remote revocation, then clear the local grant (the account mapping stays)."""
        await self.cancel()
        async with self._lock:
            record = self._accounts.current()
            confirmed = False
            if record is not None and record.grant is not None:
                try:
                    confirmed = await self._revoke(client, record, record.grant)
                except OAuthError:
                    pass
                finally:
                    record.grant = None
                    self._persist()
            return {
                "connected": False,
                "remote_revocation_confirmed": confirmed,
                "detail": None
                if confirmed
                else "Remote revocation was not confirmed. Disconnect the app in ChatGPT Settings.",
            }

    async def _revoke(self, client: httpx.AsyncClient, record: Registration, grant: Grant) -> bool:
        await self._discover(client)
        if self._revocation is None:
            return False
        status, _ = await self._request(
            client,
            "POST",
            self._revocation,
            form={
                "token": grant.refresh_token,
                "token_type_hint": "refresh_token",
                "client_id": record.client_id,
            },
            empty=True,
        )
        return status == 200

    async def close(self) -> None:
        """Shutdown stops the ephemeral authorization, never the persisted grant."""
        self._closed = True
        await self.cancel()

    async def access(self, client: httpx.AsyncClient, rejected_access: str | None = None) -> Grant:
        observed_record = self._accounts.current()
        observed = observed_record.grant if observed_record is not None else None
        async with self._lock:
            if self._closed:
                raise OAuthError("closed", "ChatGPT provider is shutting down.", 503)
            record = self._accounts.current()
            if record is None or record.grant is None:
                raise OAuthError(
                    "login_required", "Connect a ChatGPT account before inference.", 401
                )
            old = record.grant
            # Coalesce by immutable grant generation, even if OpenAI reuses the access
            # token string while rotating the refresh token.
            if old is not observed:
                rejected_access = None
            if self.clock() < old.refresh_at and rejected_access != old.access_token:
                return old
            if self.clock() < old.earliest_refresh_at:
                raise OAuthError(
                    "refresh_not_ready", "ChatGPT cannot renew this grant yet; reconnect.", 401
                )
            await self._discover(client)
            # Retire the rotating grant on disk before the exchange: a crash cannot
            # resurrect a refresh token whose remote consumption is unknown.
            record.grant = None
            self._persist()
            try:
                status, value = await self._request(
                    client,
                    "POST",
                    TOKEN_ENDPOINT,
                    form={
                        "grant_type": "refresh_token",
                        "client_id": record.client_id,
                        "refresh_token": old.refresh_token,
                        "resource": BASE_URL,
                    },
                )
                if status != 200:
                    raise OAuthError(
                        "refresh_failed", "ChatGPT renewal was refused. Reconnect.", 401
                    )
                renewed = self._parse_grant(value, old)
                if value.get("id_token"):
                    async with self.client_factory() as verifier:
                        await self._verify(
                            verifier, renewed.id_token, record.client_id, None, record.subject
                        )
                if self._closed:
                    raise OAuthError("closed", "ChatGPT provider is shutting down.", 503)
                record.grant = renewed
                self._persist()
                return renewed
            except BaseException as error:
                record.grant = None
                self._persist()
                if isinstance(error, asyncio.CancelledError):
                    raise
                raise OAuthError(
                    "reconnect_required",
                    "ChatGPT renewal could not be confirmed. Reconnect safely.",
                    401,
                ) from None

    async def authorized_models(
        self, client: httpx.AsyncClient, *, grant: Grant | None = None
    ) -> tuple[Model, ...]:
        """The account's listed models with exactly `grant` (the current one by default).

        A 401 raises CatalogRejectedError: the logical call spends its one recovery on it.
        """
        expected = grant if grant is not None else await self.access(client)
        async with self._lock:
            record = self._accounts.current()
            if self._closed or record is None or record.grant is not expected:
                raise OAuthError(
                    "grant_changed", "ChatGPT authorization changed; retry the operation.", 409
                )
            status, value = await self._request(
                client, "GET", CATALOG_ENDPOINT, access=expected.access_token
            )
            if status == 401:
                raise CatalogRejectedError(expected)
            rows = value.get("models")
            if status != 200 or not isinstance(rows, list):
                raise OAuthError(
                    "catalog_unavailable",
                    "ChatGPT model catalog is unavailable.",
                    403 if status in (401, 403) else 502,
                )
            models: list[Model] = []
            seen: set[str] = set()
            for row in rows:
                if not isinstance(row, dict):
                    raise OAuthError("invalid_response", "ChatGPT catalog row is invalid.", 502)
                if row.get("visibility") != "list":
                    continue
                identifier = text(row.get("slug"), "model slug", 256)
                name = text(row.get("display_name"), "model display name", 256)
                if identifier not in seen:
                    models.append(Model(identifier, name))
                    seen.add(identifier)
            if not models:
                raise OAuthError("no_models", "This ChatGPT account returned no models.", 403)
            return tuple(models)
