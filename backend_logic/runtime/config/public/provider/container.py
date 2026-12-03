from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import JsonValue

from ...providers.contracts import ProviderRecord, SecretName


@dataclass
class Container:
    input: ProviderRecord | None = None
    secret_names: tuple[SecretName, ...] | None = None
    common: dict[str, JsonValue] | None = None
    extension: dict[str, JsonValue] | None = None
    extension_admitted: Literal[True] | None = None
    presence: dict[str, bool] | None = None
    document: dict[str, JsonValue] | None = None
    public_admitted: Literal[True] | None = None
