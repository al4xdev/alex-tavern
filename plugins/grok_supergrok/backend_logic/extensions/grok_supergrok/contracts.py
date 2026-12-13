from dataclasses import dataclass, field
from typing import Literal

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

# The original plugin id: the credential file stays at plugins/storage/grok-supergrok/.
PLUGIN_ID = PluginId("grok-supergrok")

ISSUER = "https://auth.x.ai"
DISCOVERY = f"{ISSUER}/.well-known/openid-configuration"
DEVICE_ENDPOINT = f"{ISSUER}/oauth2/device/code"
TOKEN_ENDPOINT = f"{ISSUER}/oauth2/token"
# The account pilot accepted OAuth here; the CLI proxy rejected inference with 426. A fixed
# route prevents silent changes of endpoint or billing bucket; there is no API-key route.
BASE_URL = "https://api.x.ai/v1"
CATALOG_ENDPOINT = f"{BASE_URL}/models"
BILLING_ENDPOINT = "https://cli-chat-proxy.grok.com/v1/billing?format=credits"
CLIENT_ID = "b1a00492-073a-47ea-816f-4c329264a828"
SCOPE = "openid profile email offline_access grok-cli:access api:access"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


class OAuthError(RuntimeError):
    """Only stable local messages reach the UI, the journal or the LLM log; never bodies."""

    def __init__(self, code: str, detail: str, status: int = 400) -> None:
        super().__init__(detail)
        self.code = code
        self.status = status


@dataclass(frozen=True, slots=True)
class Tokens:
    """One immutable grant generation; identity (not the access string) coalesces refresh."""

    access: str = field(repr=False)
    refresh: str = field(repr=False)
    expires_at: float
    refresh_at: float


class CatalogRejectedError(OAuthError):
    """Catalog 401 during inference: the logical call spends its one recovery on it."""

    def __init__(self, tokens: Tokens) -> None:
        super().__init__(
            "catalog_unauthorized", "SuperGrok catalog rejected the access token.", 401
        )
        self.tokens = tokens


type Phase = Literal["pending", "connected", "denied", "expired", "error", "cancelled"]


@dataclass(slots=True)
class Flow:
    """Ephemeral device authorization; capability values are cleared when it ends."""

    nonce: str = field(repr=False)
    device_code: str = field(repr=False)
    user_code: str = field(repr=False)
    verification_uri: str = field(repr=False)
    expires_at: float
    deadline: float
    interval: float
    phase: Phase = "pending"
    error: str | None = None

    def public(self) -> dict[str, JsonValue]:
        pending = self.phase == "pending"
        return {
            "flow_id": self.nonce,
            "phase": self.phase,
            "user_code": self.user_code if pending else "",
            "verification_uri": self.verification_uri if pending else "",
            "expires_at": self.expires_at,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class Model:
    id: str
    context_window: int | None
    max_completion_tokens: int | None

    def public(self) -> dict[str, JsonValue]:
        document: dict[str, JsonValue] = {"id": self.id, "name": self.id}
        if self.context_window is not None:
            document["context_window"] = self.context_window
        if self.max_completion_tokens is not None:
            document["max_completion_tokens"] = self.max_completion_tokens
        return document
