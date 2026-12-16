from dataclasses import dataclass, field
from typing import Literal

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

# The original plugin id: the credential file stays at plugins/storage/codex-oauth/.
PLUGIN_ID = PluginId("codex-oauth")

ISSUER = "https://auth.openai.com"
DISCOVERY = f"{ISSUER}/.well-known/openid-configuration"
AUTHORIZE_ENDPOINT = f"{ISSUER}/api/accounts/authorize"
TOKEN_ENDPOINT = f"{ISSUER}/api/accounts/oauth/token"
JWKS_ENDPOINT = f"{ISSUER}/.well-known/jwks.json"
# The public Responses route of the documented Sign in with ChatGPT flow; no CLI login,
# private ChatGPT backend or API-key route exists here.
BASE_URL = "https://api.openai.com/v1"
CATALOG_ENDPOINT = f"{BASE_URL}/models"
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
REQUIRED_SCOPES = frozenset(SCOPE.split())


class OAuthError(RuntimeError):
    """Only stable local messages reach the UI or the LLM log; never bodies or tokens."""

    def __init__(self, code: str, detail: str, status: int = 400) -> None:
        super().__init__(detail)
        self.code = code
        self.status = status


@dataclass(frozen=True, slots=True)
class Grant:
    """One immutable grant generation; identity (not the access string) coalesces refresh."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    id_token: str = field(repr=False)
    scopes: tuple[str, ...]
    expires_at: float
    refresh_at: float
    earliest_refresh_at: float

    def sensitive_values(self) -> tuple[str, ...]:
        return (self.access_token, self.refresh_token, self.id_token)


class CatalogRejectedError(OAuthError):
    """Catalog 401 during inference: the logical call spends its one recovery on it."""

    def __init__(self, grant: Grant) -> None:
        super().__init__("catalog_unauthorized", "ChatGPT rejected catalog authorization.", 401)
        self.grant = grant


@dataclass(slots=True)
class Registration:
    """One account's issued client; its grant is None while disconnected."""

    registration_id: str
    client_id: str
    subject: str = field(repr=False)
    email: str | None = field(repr=False)
    label: str
    grant: Grant | None = field(repr=False)


@dataclass(slots=True)
class Accounts:
    """The credential document: a durable host identity, the active account, all accounts."""

    host_id: str
    active: str | None
    registrations: dict[str, Registration]

    def current(self) -> Registration | None:
        return self.registrations.get(self.active) if self.active is not None else None


type Phase = Literal[
    "pending", "exchanging", "connected", "denied", "expired", "error", "cancelled"
]


@dataclass(slots=True)
class Flow:
    """One loopback authorization; state, nonce and PKCE verifier are cleared when it ends."""

    flow_id: str = field(repr=False)
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    verifier: str = field(repr=False)
    redirect_uri: str
    registration_id: str | None
    client_id: str
    expires_at: float
    phase: Phase = "pending"
    error: str | None = None

    def public(self) -> dict[str, JsonValue]:
        return {
            "flow_id": self.flow_id,
            "phase": self.phase,
            "expires_at": self.expires_at,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class Model:
    id: str
    name: str

    def public(self) -> dict[str, JsonValue]:
        return {"id": self.id, "name": self.name}
