"""A scripted xAI behind httpx.MockTransport; no socket is ever opened."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import httpx
from backend_logic.extensions.grok_supergrok.contracts import (
    BILLING_ENDPOINT,
    CATALOG_ENDPOINT,
    DEVICE_ENDPOINT,
    DEVICE_GRANT,
    DISCOVERY,
    ISSUER,
    TOKEN_ENDPOINT,
)

from backend_logic.storage.files import JsonValue

type Reply = tuple[int, JsonValue]

DISCOVERY_DOCUMENT: dict[str, JsonValue] = {
    "issuer": ISSUER,
    "token_endpoint": TOKEN_ENDPOINT,
    "device_authorization_endpoint": DEVICE_ENDPOINT,
    "grant_types_supported": [DEVICE_GRANT, "refresh_token"],
}
CATALOG: dict[str, JsonValue] = {
    "data": [
        {"id": "grok-4.20-0309-non-reasoning", "context_window": 131072},
        {"id": "grok-image", "api_backend": "image"},
        {"id": "grok-4.20-0309-non-reasoning"},
    ]
}


def grant(access: str, refresh: str | None = "refresh-1", lifetime: int = 3600) -> JsonValue:
    document: dict[str, JsonValue] = {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": lifetime,
        "scope": "openid offline_access grok-cli:access api:access",
    }
    if refresh is not None:
        document["refresh_token"] = refresh
    return document


@dataclass
class Seen:
    method: str
    url: str
    form: dict[str, str]
    authorization: str
    body: JsonValue


@dataclass
class FakeXai:
    """Each endpoint answers from its queue (the last answer repeats); every request is kept."""

    replies: dict[str, list[Reply]] = field(default_factory=dict)
    seen: list[Seen] = field(default_factory=list)
    on_request: Callable[[Seen], None] | None = None

    def script(self, url: str, *replies: Reply) -> None:
        self.replies[url] = list(replies)

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        content = request.content.decode()
        form = (
            {key: values[0] for key, values in parse_qs(content).items()}
            if request.headers.get("content-type", "").startswith(
                "application/x-www-form-urlencoded"
            )
            else {}
        )
        body: JsonValue = (
            json.loads(content)
            if request.headers.get("content-type") == "application/json"
            else None
        )
        seen = Seen(request.method, url, form, request.headers.get("authorization", ""), body)
        self.seen.append(seen)
        if self.on_request is not None:
            self.on_request(seen)
        if url == DISCOVERY and url not in self.replies:
            return httpx.Response(200, json=DISCOVERY_DOCUMENT)
        if url == CATALOG_ENDPOINT and url not in self.replies:
            return httpx.Response(200, json=CATALOG)
        queue = self.replies.get(url)
        if not queue:
            return httpx.Response(404, json={"error": "unexpected", "url": url})
        status, reply = queue.pop(0) if len(queue) > 1 else queue[0]
        return httpx.Response(status, json=reply)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def posts(self, url: str) -> list[Seen]:
        return [item for item in self.seen if item.url == url and item.method == "POST"]

    def gets(self, url: str) -> list[Seen]:
        return [item for item in self.seen if item.url == url and item.method == "GET"]


__all__ = ["BILLING_ENDPOINT", "CATALOG", "FakeXai", "Seen", "grant"]
