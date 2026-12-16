from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import JsonValue

from ..contracts import ProviderExtension, ProviderSettings, Secret, SecretName
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    document: dict[str, JsonValue] | None = None
    settings: ProviderSettings | None = None
    endpoint_admitted: Literal[True] | None = None
    extension: ProviderExtension | None = None
    extension_admitted: Literal[True] | None = None
    secrets: dict[SecretName, Secret] | None = None
