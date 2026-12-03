from dataclasses import dataclass, field
from typing import Literal

from ...application.contracts import ApplicationSettings
from ...providers.contracts import ProviderExtension, ProviderSettings, Secret, SecretName
from ..contracts import ActiveConfiguration


@dataclass
class Container:
    input: ActiveConfiguration | None = field(default=None, repr=False)
    application: ApplicationSettings | None = None
    settings: ProviderSettings | None = field(default=None, repr=False)
    secrets: dict[SecretName, Secret] | None = field(default=None, repr=False)
    extension: ProviderExtension | None = field(default=None, repr=False)
    snapshot_confirmed: Literal[True] | None = None
