"""Core-private binding/observability ports, not values returned by the plugin model API."""

from dataclasses import dataclass
from typing import Protocol

from backend_logic.runtime.application.contracts import ModelBinding
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue

from ..contracts import PluginId


@dataclass(frozen=True, repr=False)
class Binding:
    plugin_id: PluginId
    session_id: SessionId
    turn_number: int
    operation_id: str | None
    model: ModelBinding


@dataclass(frozen=True, repr=False)
class ModelAccess:
    plugin_id: PluginId
    session_id: SessionId
    turn_number: int
    operation_id: str | None
    max_tokens: TokenCount
    # Caller-defined native envelope metadata: it need not be a string or present.
    schema_name: JsonValue


class AccessObserver(Protocol):
    def model_call(self, access: ModelAccess, *, sensitive_values: tuple[str, ...]) -> None:
        """Synchronous CORE-PRIVATE observation; not authorization or dispatch confirmation.

        Called once after basic SDK shape checks, before message/definition admission and
        the gateway. Failure stops that call; no retries, fallback or durable receipt.
        Observer must not retain caller aliases, mutate runtime/caller inputs or invoke a
        model. It owns sanitization BEFORE persistence/publication (secret keys, URL parts
        and supplied known-secret values), append/read serialization and resource lifetime.
        No concrete event journal is implemented here. Never hand this port/secrets to
        plugin-facing contexts or interpret a manifest warning as a capability grant.
        """
        ...
