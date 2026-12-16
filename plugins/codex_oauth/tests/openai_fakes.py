"""A scripted OpenAI identity/inference service behind httpx.MockTransport, with a real RSA
signing key so ID tokens are verified exactly as in production. No socket is opened."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import httpx
import jwt
from backend_logic.extensions.codex_oauth.contracts import (
    AUTHORIZE_ENDPOINT,
    CATALOG_ENDPOINT,
    DISCOVERY,
    ISSUER,
    JWKS_ENDPOINT,
    SCOPE,
    TOKEN_ENDPOINT,
)
from cryptography.hazmat.primitives.asymmetric import rsa

from backend_logic.storage.files import JsonValue

type Reply = tuple[int, JsonValue]

REVOCATION = f"{ISSUER}/api/accounts/oauth/revoke"
RESPONSES = "https://api.openai.com/v1/responses"
CLIENT = "client_issued-1"
SUBJECT = "user-123"
MODELS: JsonValue = {
    "models": [
        {"slug": "gpt-5.1-codex", "display_name": "GPT-5.1 Codex", "visibility": "list"},
        {"slug": "internal", "display_name": "Hidden", "visibility": "hide"},
    ]
}

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PUBLIC: dict[str, JsonValue] = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(_KEY.public_key()))
_PUBLIC.update({"kid": "key-1", "use": "sig", "alg": "RS256"})


def id_token(
    nonce: str | None,
    *,
    audience: str = CLIENT,
    subject: str = SUBJECT,
    issuer: str = ISSUER,
    lifetime: int = 3600,
    kid: str = "key-1",
    email: str | None = "owner@example.test",
) -> str:
    now = int(time.time())
    claims: dict[str, JsonValue] = {
        "iss": issuer,
        "aud": audience,
        "sub": subject,
        "iat": now,
        "exp": now + lifetime,
    }
    if nonce is not None:
        claims["nonce"] = nonce
    if email is not None:
        claims["email"] = email
    return jwt.encode(claims, _KEY, algorithm="RS256", headers={"kid": kid})


def grant(access: str, refresh: str, token: str, *, scope: str | None = SCOPE) -> JsonValue:
    document: dict[str, JsonValue] = {
        "access_token": access,
        "refresh_token": refresh,
        "id_token": token,
        "token_type": "Bearer",
        "expires_in": 3600,
    }
    if scope is not None:
        document["scope"] = scope
    return document


def discovery(*, revocation: str | None = REVOCATION) -> dict[str, JsonValue]:
    document: dict[str, JsonValue] = {
        "issuer": ISSUER,
        "authorization_endpoint": AUTHORIZE_ENDPOINT,
        "token_endpoint": TOKEN_ENDPOINT,
        "jwks_uri": JWKS_ENDPOINT,
    }
    if revocation is not None:
        document["revocation_endpoint"] = revocation
    return document


@dataclass
class Seen:
    method: str
    url: str
    form: dict[str, str]
    authorization: str
    body: JsonValue


@dataclass
class FakeOpenAI:
    """Each endpoint answers from its queue (the last answer repeats); requests are kept."""

    replies: dict[str, list[Reply]] = field(default_factory=dict)
    seen: list[Seen] = field(default_factory=list)
    on_request: Callable[[Seen], None] | None = None
    stream: bytes = b""

    def script(self, url: str, *replies: Reply) -> None:
        self.replies[url] = list(replies)

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        content = request.content.decode()
        is_form = request.headers.get("content-type", "").startswith(
            "application/x-www-form-urlencoded"
        )
        form = {key: values[0] for key, values in parse_qs(content).items()} if is_form else {}
        body: JsonValue = (
            json.loads(content)
            if request.headers.get("content-type") == "application/json"
            else None
        )
        seen = Seen(request.method, url, form, request.headers.get("authorization", ""), body)
        self.seen.append(seen)
        if self.on_request is not None:
            self.on_request(seen)
        defaults: dict[str, JsonValue] = {
            DISCOVERY: discovery(),
            JWKS_ENDPOINT: {"keys": [_PUBLIC]},
            CATALOG_ENDPOINT: MODELS,
        }
        queue = self.replies.get(url)
        if not queue:
            if url == RESPONSES and self.stream:
                return httpx.Response(
                    200, content=self.stream, headers={"content-type": "text/event-stream"}
                )
            if url in defaults:
                return httpx.Response(200, json=defaults[url])
            return httpx.Response(404, json={"error": "unexpected", "url": url})
        status, reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if url == REVOCATION and reply is None:
            return httpx.Response(status)
        return httpx.Response(status, json=reply)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def posts(self, url: str) -> list[Seen]:
        return [item for item in self.seen if item.url == url and item.method == "POST"]

    def gets(self, url: str) -> list[Seen]:
        return [item for item in self.seen if item.url == url and item.method == "GET"]


def sse(*events: JsonValue) -> bytes:
    frames = []
    for event in events:
        kind = event.get("type") if isinstance(event, dict) else None
        frames.append(f"event: {kind}\ndata: {json.dumps(event)}\n\n")
    return "".join(frames).encode()
